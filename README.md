# SMS & MMS Gateway Hub — v3.0

[![GitHub](https://img.shields.io/badge/GitHub-Repository-181717?style=flat&logo=github)](https://github.com/oracle7/sms-gateway)
[![Codeberg](https://img.shields.io/badge/Codeberg-Repository-2185d0?style=flat&logo=codeberg)](https://codeberg.org/oracle7/sms-gateway)

A self-hosted, real-time SMS/MMS messaging hub built with **FastAPI**, **SQLite (WAL)**, and **Server-Sent Events (SSE)**, designed for **Firefox** behind an internal VPN/Nginx reverse proxy and paired with a **Pixel 6** running [SMS Gateway for Android](https://docs.sms-gate.app/).

---

## Key Features

- **HIPAA-Ready Access Control:** Individual accounts (`admin` and `staff`), Argon2id password hashing, failed-login lockout, CSRF protection, strict `Content-Security-Policy` & `no-store` cache headers, standardized overnight session reset (`00:05 America/New_York`, with optional server-configured idle timeout), and private authenticated MMS attachment serving (`/api/attachments/{id}`).
- **Immutable Audit Trail (`audit_logs`):** Append-only SQLite table protected by `BEFORE UPDATE` and `BEFORE DELETE` triggers plus a SHA-256 hash chain, with an Admin viewer, CSV/JSON export, and cryptographic integrity verification (zero message body/PHI stored in logs).
- **Clinic Queue & Asymmetric Read Tracking:**
  - **Staff** owns the clinic queue: opening a thread marks inbound messages read for everyone.
  - **Admin** silences unread indicators for that admin user only, leaving alerts active for front-desk staff until they review the conversation.
  - Includes an **`Unread (N)`** FIFO filter tab (oldest first), a **`Mark as unread`** button, a sliding red top alert banner that jumps to the oldest unread conversation, pulsing window borders, optional audio chime (`airport_ding.mp3`), and strictly PHI-free Firefox desktop notifications.
- **Soft-Delete & Archiving:** Clinical records are never hard-deleted. Conversations can be archived/unarchived (auto-reopening when a patient replies), individual messages can be hidden (with admin-only inspection and restoration), and contacts support soft-delete/restore.
- **Safe Dev vs. Production Mode (`APP_ENV_DEV`):**
  - `APP_ENV_DEV=true`: displays unmistakable test banners, `TEST MODE` badges, a post-login splash notice, and a 5-second `[Simulated Reply]` echo simulator without touching the real Pixel 6.
  - `APP_ENV_DEV=false`: disables all dev indicators and automatically registers missing Pixel 6 webhooks on startup (using fixed `smsgw-v3-*` IDs to avoid duplicates) when `SERVER_URL` is configured.
- **Firefox-First Zero-CDN Frontend:** Deterministic pure CSS layout with smooth accessible animations (`prefers-reduced-motion`), a 100% local emoji picker, resilient SSE with heartbeat watchdog, smart `build_id` auto-reload (defers while typing), and `Build N · YYYY-MM-DD` versioning.
- **Lossless v2 -> v3 Migration:** Standalone CLI (`scripts/migrate_v2_to_v3.py`) with `--dry-run`, SQLite Online Backup API snapshot, private media migration, duplicate contact merging, and full count/integrity reconciliation.

---

## Directory Layout

```text
sms-gateway-v3/
├── main.py                      # FastAPI app, lifespan (session reaper + webhook sync), CSP/security headers
├── config.py                    # Environment settings (pydantic-settings)
├── database.py                  # SQLite WAL engine, foreign_keys=ON, audit_logs immutability triggers
├── models.py                    # SQLAlchemy 2.0 ORM models
├── schemas.py                   # Pydantic v2 request/response schemas
├── version.py                   # Build N · YYYY-MM-DD display version & BUILD_ID for SSE auto-reload
├── gw-update.sh                 # Automated server updater (stop -> git pull -> pip -> merge .env -> start)
├── start_app.sh                 # Single-worker Uvicorn launcher
│
├── services/
│   ├── audit.py                 # Hash-chained immutable audit logger, verifier, CSV/JSON export
│   ├── auth.py                  # Cookie sessions, CSRF, RBAC, lockout, daily cutoff & webhook HMAC/IP guard
│   ├── broadcaster.py           # In-memory SSE pub/sub hub with heartbeat & per-session disconnect
│   ├── gateway_client.py        # Async Pixel 6 client (/messages, /health, /webhooks)
│   ├── media.py                 # Private MEDIA_DIR storage & path-traversal protection
│   ├── phone.py                 # Canonical E.164, shortcode, and unknown sender normalization
│   ├── security.py              # Argon2id hashing, tokens, HMAC-SHA256 verification, payload sanitization
│   └── threads.py               # Transactional thread summaries & Model A per-user unread computation
│
├── routers/
│   ├── admin.py                 # User management, active sessions, audit log viewer/export/verify
│   ├── attachments.py           # Authenticated private MMS media serving
│   ├── auth.py                  # Login, logout, me, heartbeat, sessions, change-password
│   ├── contacts.py              # Address book CRUD + soft-delete/restore
│   ├── events.py                # Authenticated SSE stream (/events)
│   ├── health.py                # Liveness (/health/live), Pixel 6 status, system:ping, version
│   ├── messages.py              # Send SMS (or dev echo), hide/restore messages
│   ├── pages.py                 # Server-rendered Jinja2 pages (/login, /, /contacts, /admin)
│   ├── threads.py               # Paginated threads, messages, mark-read, mark-unread, archive/unarchive
│   └── webhooks.py              # Pixel 6 /webhook/inbound and /webhook/status
│
├── scripts/
│   ├── manage_users.py          # CLI: create-admin, create-user, reset-password, unlock-user, list-users
│   ├── manage_webhooks.py       # Supervised CLI: list / clear webhooks on Pixel 6
│   ├── merge_env.py             # Interactive .env.example -> .env merger with timestamped backups
│   ├── migrate_v2_to_v3.py      # Standalone lossless v2 -> v3 database & media migration
│   └── verify_audit_chain.py    # Independent CLI verifier for audit_logs SHA-256 chain
│
├── templates/                   # Jinja2 templates (zero external CDNs, zero inline JS)
├── static/                      # Pure CSS modules, vanilla JS modules, and airport_ding.mp3
├── tests/                       # Pytest suite
└── docs/
    └── deployment-nginx.md      # Nginx HTTPS/SSE, systemd, Pixel 6 HMAC, and migration runbook
```

---

## Database Schema Overview

| Table | Purpose |
| --- | --- |
| `users` | Clinic user accounts (`admin` / `staff`), Argon2id hashes, lockout counters |
| `sessions` | Server-side sessions, SHA-256 token hashes, CSRF tokens, daily cutoff expiry |
| `contacts` | Address book with canonical phone numbers and soft-delete (`deleted_at`) |
| `threads` | Per-conversation metadata, last message summary, clinic unread count, `archived_at` |
| `thread_reads` | Per-user read watermarks & `force_unread` state for Model A asymmetric tracking |
| `messages` | Inbound/outbound SMS & MMS records, `sent_by_user_id`, delivery flags, `deleted_at` |
| `message_attachments` | Private MMS attachment metadata pointing to `MEDIA_DIR` (`storage_key`, `sha256`) |
| `mms_pending` | Two-phase `mms:received` -> `mms:downloaded` correlation buffer |
| `audit_logs` | Immutable, hash-chained security & state-change audit trail |
| `raw_webhooks` | Sanitized webhook payloads (base64 stripped, routine pings skipped, 30-day retention) |

---

## Quick Start (Local Development)

```bash
cp .env.example .env
pip install -r requirements.txt
python scripts/manage_users.py create-admin --username doctor --display-name "Dr. Smith"
uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

> **Note:** Set `APP_ENV_DEV=true` in `.env` for local or staging testing, and `SESSION_COOKIE_SECURE=false` when testing over plain HTTP. Single-worker mode (`--workers 1`) is required for the in-memory SSE broadcaster and linear SQLite audit hash chain.

---

## Operations & CLI Tools

- **Update an existing server safely:**
  ```bash
  chmod +x gw-update.sh
  sudo ./gw-update.sh
  ```
- **Migrate an existing v2 database (`sms_gateway_1937.db`):**
  ```bash
  python scripts/migrate_v2_to_v3.py --source ./sms_gateway_1937.db --target ./data/sms_gateway_v3.db --dry-run
  python scripts/migrate_v2_to_v3.py --source ./sms_gateway_1937.db --target ./data/sms_gateway_v3.db --backup-dir ./backups
  ```
- **Manage user accounts:**
  ```bash
  python scripts/manage_users.py list-users
  python scripts/manage_users.py create-user --username lori --display-name "Lori" --role staff
  python scripts/manage_users.py reset-password --username lori
  ```
- **Inspect or clear webhooks on the Pixel 6:**
  ```bash
  python scripts/manage_webhooks.py list --pixel 192.168.1.50
  python scripts/manage_webhooks.py clear --pixel 192.168.1.50
  ```
- **Verify audit log cryptographic integrity:**
  ```bash
  python scripts/verify_audit_chain.py
  ```

For full production deployment instructions (Nginx HTTPS/SSE proxy, `systemd` service, Pixel 6 HMAC signing, and cutover runbook), see [docs/deployment-nginx.md](docs/deployment-nginx.md).

---

## Running Tests

```bash
pip install -r requirements-dev.txt
pytest -v
```
