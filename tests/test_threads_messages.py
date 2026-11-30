from datetime import timedelta
from unittest.mock import AsyncMock

from database import utc_now
from models import Message, Thread
from routers import messages as messages_router
from services.threads import recompute_thread_summary
from tests.conftest import login_client


def test_threads_pagination_beyond_500_cap(isolated_env):
    SessionLocal = isolated_env["SessionLocal"]
    db = SessionLocal()
    now = utc_now()
    try:
        # Insert 60 threads with 11 messages each = 660 messages (> 500 v2 cap!)
        for i in range(60):
            phone = f"+1929555{i:04d}"
            db.add(Thread(contact_phone=phone, created_at=now, updated_at=now))
        db.flush()
        for i in range(60):
            phone = f"+1929555{i:04d}"
            for j in range(11):
                db.add(
                    Message(
                        contact_phone=phone,
                        direction="inbound",
                        sender=phone,
                        recipient="+19296141937",
                        body=f"Msg {j} for thread {i}",
                        timestamp=now - timedelta(minutes=(60 - i) * 20 + (11 - j)),
                        status="received",
                        is_delivered=True,
                    )
                )
        db.commit()
        for i in range(60):
            recompute_thread_summary(db, f"+1929555{i:04d}")
        db.commit()
    finally:
        db.close()

    staff_client, _ = login_client("lori", "LoriStaffPass1234!")
    page1 = staff_client.get("/api/threads?status=active&limit=50&offset=0").json()
    assert page1["total"] == 60
    assert len(page1["items"]) == 50
    assert page1["has_more"] is True

    page2 = staff_client.get("/api/threads?status=active&limit=50&offset=50").json()
    assert len(page2["items"]) == 10
    assert page2["has_more"] is False


def test_send_sms_records_sender_and_shared_mark_read(isolated_env, monkeypatch):
    monkeypatch.setattr(messages_router, "send_sms_to_gateway", AsyncMock(return_value="gw-out-1"))

    lori_client, lori_csrf = login_client("lori", "LoriStaffPass1234!")
    send_res = lori_client.post(
        "/api/messages/",
        headers={"X-CSRF-Token": lori_csrf},
        json={"recipient": "(929) 555-7777", "body": "Your appointment is confirmed."},
    )
    assert send_res.status_code == 200
    msg = send_res.json()
    assert msg["contact_phone"] == "+19295557777"
    assert msg["direction"] == "outbound"
    assert msg["sent_by_display_name"] == "Lori"

    # Inbound reply arrives
    lori_client.post(
        "/webhook/inbound",
        json={"event": "sms:received", "payload": {"messageId": "gw-in-1", "sender": "+19295557777", "message": "Thank you!"}},
    )

    doc_client, doc_csrf = login_client("doctor", "DoctorPass1234!")
    threads_before = doc_client.get("/api/threads").json()
    assert threads_before["total_unread_active"] == 1

    # Doctor marks read -> cleared for Doctor, still unread for Lori under Model A
    mr = doc_client.post("/api/threads/+19295557777/mark-read", headers={"X-CSRF-Token": doc_csrf})
    assert mr.status_code == 200
    assert mr.json()["unread_count"] == 0

    assert doc_client.get("/api/threads").json()["total_unread_active"] == 0
    assert lori_client.get("/api/threads").json()["total_unread_active"] == 1

    # Lori marks read -> cleared for Lori too
    mr_lori = lori_client.post("/api/threads/+19295557777/mark-read", headers={"X-CSRF-Token": lori_csrf})
    assert mr_lori.status_code == 200
    assert lori_client.get("/api/threads").json()["total_unread_active"] == 0


def test_model_a_asymmetric_read_unread_queue_and_mark_unread(isolated_env):
    lori_client, lori_csrf = login_client("lori", "LoriStaffPass1234!")
    doc_client, doc_csrf = login_client("doctor", "DoctorPass1234!")

    # Patient 1 arrives first (oldest), Patient 2 arrives second (newer)
    lori_client.post(
        "/webhook/inbound",
        json={"event": "sms:received", "payload": {"messageId": "ma-1", "sender": "+19295550101", "message": "Oldest msg"}},
    )
    lori_client.post(
        "/webhook/inbound",
        json={"event": "sms:received", "payload": {"messageId": "ma-2", "sender": "+19295550102", "message": "Newer msg"}},
    )

    # Unread tab returns oldest unread first, and oldest_unread_phone points to Patient 1
    lori_unread = lori_client.get("/api/threads?status=unread").json()
    assert lori_unread["unread_threads_count"] == 2
    assert lori_unread["oldest_unread_phone"] == "+19295550101"
    assert [t["contact_phone"] for t in lori_unread["items"]] == ["+19295550101", "+19295550102"]

    # Doctor (admin) reads Patient 1 -> cleared for Doctor ONLY; still unread for Lori!
    doc_read = doc_client.post("/api/threads/+19295550101/mark-read", headers={"X-CSRF-Token": doc_csrf})
    assert doc_read.status_code == 200

    doc_unread = doc_client.get("/api/threads?status=unread").json()
    assert doc_unread["unread_threads_count"] == 1
    assert doc_unread["oldest_unread_phone"] == "+19295550102"

    lori_still_unread = lori_client.get("/api/threads?status=unread").json()
    assert lori_still_unread["unread_threads_count"] == 2
    assert lori_still_unread["oldest_unread_phone"] == "+19295550101"

    # Lori (staff) reads Patient 1 -> cleared for the entire clinic
    lori_read = lori_client.post("/api/threads/+19295550101/mark-read", headers={"X-CSRF-Token": lori_csrf})
    assert lori_read.status_code == 200
    assert lori_client.get("/api/threads?status=unread").json()["unread_threads_count"] == 1
    assert doc_client.get("/api/threads?status=unread").json()["unread_threads_count"] == 1

    # Lori marks Patient 1 back as unread -> returns to Unread queue
    mu = lori_client.post("/api/threads/+19295550101/mark-unread", headers={"X-CSRF-Token": lori_csrf})
    assert mu.status_code == 200
    lori_after_mu = lori_client.get("/api/threads?status=unread").json()
    assert lori_after_mu["unread_threads_count"] == 2
