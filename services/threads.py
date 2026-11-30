from datetime import datetime
from typing import Dict, List, Literal, Optional, Tuple

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from database import ensure_utc, utc_now
from models import Contact, Message, MessageAttachment, Thread, ThreadRead
from schemas import ThreadResponse
from services.phone import format_phone_display, normalize_contact_phone


def get_or_create_thread(db: Session, contact_phone: str) -> Thread:
    canonical = normalize_contact_phone(contact_phone)
    thread = db.query(Thread).filter(Thread.contact_phone == canonical).first()
    if not thread:
        now = utc_now()
        thread = Thread(
            contact_phone=canonical,
            unread_count=0,
            created_at=now,
            updated_at=now,
        )
        db.add(thread)
        db.flush()
    return thread


def recompute_thread_summary(db: Session, contact_phone: str) -> Thread:
    """
    Recomputes a thread's latest non-deleted message preview, direction, timestamp,
    and clinic-wide unread_count from the messages table.
    """
    thread = get_or_create_thread(db, contact_phone)
    canonical = thread.contact_phone

    latest = (
        db.query(Message)
        .filter(
            Message.contact_phone == canonical,
            Message.deleted_at.is_(None),
        )
        .order_by(Message.timestamp.desc(), Message.id.desc())
        .first()
    )

    unread = (
        db.query(func.count(Message.id))
        .filter(
            Message.contact_phone == canonical,
            Message.direction == "inbound",
            Message.deleted_at.is_(None),
            Message.read_at.is_(None),
        )
        .scalar()
        or 0
    )

    if latest:
        preview = (latest.body or "").strip()
        if not preview:
            has_att = (
                db.query(MessageAttachment.id)
                .filter(MessageAttachment.message_id == latest.id)
                .first()
                is not None
            )
            preview = "[Media attachment]" if has_att else "[MMS message]"
        if len(preview) > 160:
            preview = preview[:157] + "..."

        thread.last_message_id = latest.id
        thread.last_message_at = latest.timestamp
        thread.last_message_preview = preview
        thread.last_message_direction = latest.direction
    else:
        thread.last_message_id = None
        thread.last_message_at = None
        thread.last_message_preview = ""
        thread.last_message_direction = None

    thread.unread_count = int(unread)
    thread.updated_at = utc_now()
    db.flush()
    return thread


def compute_user_unread_map(
    db: Session,
    user_id: int,
) -> Tuple[Dict[str, int], Dict[str, datetime]]:
    """
    Computes per-thread unread counts and oldest unread message timestamps for a
    given user under Model A asymmetric read rules:
    - Messages with read_at IS NOT NULL (marked read by staff) are read for everyone.
    - Messages with read_at IS NULL are still unread unless this user has a
      ThreadRead.last_read_at >= msg.timestamp (and force_unread is False).
    """
    user_reads: Dict[str, ThreadRead] = {
        tr.contact_phone: tr
        for tr in db.query(ThreadRead).filter(ThreadRead.user_id == user_id).all()
    }

    unread_msgs = (
        db.query(Message.contact_phone, Message.timestamp)
        .filter(
            Message.direction == "inbound",
            Message.deleted_at.is_(None),
            Message.read_at.is_(None),
        )
        .all()
    )

    counts: Dict[str, int] = {}
    oldest_ts: Dict[str, datetime] = {}

    for phone, ts in unread_msgs:
        msg_ts = ensure_utc(ts)
        tr = user_reads.get(phone)
        if tr and not tr.force_unread and tr.last_read_at is not None:
            if msg_ts <= ensure_utc(tr.last_read_at):
                continue
        counts[phone] = counts.get(phone, 0) + 1
        if phone not in oldest_ts or msg_ts < oldest_ts[phone]:
            oldest_ts[phone] = msg_ts

    for phone, tr in user_reads.items():
        if tr.force_unread:
            counts[phone] = max(counts.get(phone, 0), 1)
            if phone not in oldest_ts:
                oldest_ts[phone] = ensure_utc(tr.updated_at) or utc_now()

    return counts, oldest_ts


def thread_to_schema(
    thread: Thread,
    contact: Optional[Contact],
    unread_override: Optional[int] = None,
) -> ThreadResponse:
    active_contact = contact if (contact and contact.deleted_at is None) else None
    effective_unread = (
        unread_override if unread_override is not None else (thread.unread_count or 0)
    )
    return ThreadResponse(
        contact_phone=thread.contact_phone,
        display_phone=format_phone_display(thread.contact_phone),
        contact_name=active_contact.name if active_contact else None,
        contact_notes=active_contact.notes if active_contact else None,
        last_message_id=thread.last_message_id,
        last_message_at=thread.last_message_at,
        last_message_preview=thread.last_message_preview or "",
        last_message_direction=thread.last_message_direction,
        unread_count=effective_unread,
        archived_at=thread.archived_at,
    )


def list_threads(
    db: Session,
    *,
    user_id: int,
    status: Literal["active", "unread", "archived"] = "active",
    q: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> Tuple[List[ThreadResponse], int, int, int, Optional[str]]:
    """
    Returns paginated threads with user-effective unread counts, total active unread
    messages, total unread active threads, and the oldest unread thread phone.
    """
    counts, oldest_ts = compute_user_unread_map(db, user_id)

    active_phones = {
        row[0]
        for row in db.query(Thread.contact_phone).filter(Thread.archived_at.is_(None)).all()
    }
    unread_active_phones = [p for p, c in counts.items() if c > 0 and p in active_phones]
    total_unread_active = sum(counts[p] for p in unread_active_phones)
    unread_threads_count = len(unread_active_phones)
    oldest_unread_phone: Optional[str] = None
    if unread_active_phones:
        oldest_unread_phone = min(
            unread_active_phones,
            key=lambda p: (oldest_ts.get(p) or utc_now(), p),
        )

    query = db.query(Thread, Contact).outerjoin(
        Contact,
        (Contact.phone_number == Thread.contact_phone) & (Contact.deleted_at.is_(None)),
    )

    if status == "archived":
        query = query.filter(Thread.archived_at.is_not(None))
    elif status == "unread":
        if not unread_active_phones:
            return [], 0, total_unread_active, unread_threads_count, oldest_unread_phone
        query = query.filter(
            Thread.archived_at.is_(None),
            Thread.contact_phone.in_(unread_active_phones),
        )
    else:
        query = query.filter(Thread.archived_at.is_(None))

    if q and q.strip():
        term = q.strip()
        like_term = f"%{term}%"
        digits_only = "".join(ch for ch in term if ch.isdigit())
        matching_msg_phones = (
            db.query(Message.contact_phone)
            .filter(Message.deleted_at.is_(None), Message.body.ilike(like_term))
            .distinct()
        )
        filters = [
            Thread.contact_phone.ilike(like_term),
            Contact.name.ilike(like_term),
            Thread.contact_phone.in_(matching_msg_phones),
        ]
        if digits_only:
            filters.append(Thread.contact_phone.ilike(f"%{digits_only}%"))
        query = query.filter(or_(*filters))

    if status == "unread":
        all_rows = query.all()
        all_rows.sort(
            key=lambda pair: (
                oldest_ts.get(pair[0].contact_phone) or utc_now(),
                pair[0].contact_phone,
            )
        )
        total = len(all_rows)
        rows = all_rows[offset : offset + limit]
    else:
        total = query.count()
        rows = (
            query.order_by(Thread.last_message_at.desc().nullslast(), Thread.updated_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    items = [
        thread_to_schema(t, c, unread_override=counts.get(t.contact_phone, 0))
        for t, c in rows
    ]
    return items, int(total), int(total_unread_active), int(unread_threads_count), oldest_unread_phone
