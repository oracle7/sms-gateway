import asyncio
import time
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
from fastapi.testclient import TestClient

from config import settings
from main import app
from scripts.manage_webhooks import clear_webhooks_sync, list_webhooks_sync
from services import gateway_client
from tests.conftest import login_client


def test_prod_mode_hides_all_dev_indicators(isolated_env, monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV_DEV", False)

    client = TestClient(app)
    login_html = client.get("/login").text
    assert "DEVELOPMENT / TEST MODE" not in login_html

    auth_client, _ = login_client("lori", "LoriStaffPass1234!")
    index_html = auth_client.get("/").text
    assert "DEVELOPMENT / TEST MODE" not in index_html
    assert "dev-splash-modal" not in index_html
    assert "Pixel 6 (Simulated)" not in index_html


def test_dev_mode_ui_splash_and_echo_simulation(isolated_env, monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV_DEV", True)
    monkeypatch.setattr(settings, "DEV_ECHO_DELAY_SECONDS", 0.05)

    called_real_gateway = False

    async def fake_real_send(*args, **kwargs):
        nonlocal called_real_gateway
        called_real_gateway = True
        return "should-not-run"

    monkeypatch.setattr("routers.messages.send_sms_to_gateway", fake_real_send)

    with TestClient(app) as lori_client:
        login_html = lori_client.get("/login").text
        assert "DEVELOPMENT / TEST MODE" in login_html

        login_res = lori_client.post(
            "/api/auth/login",
            json={"username": "lori", "password": "LoriStaffPass1234!"},
        )
        assert login_res.status_code == 200
        lori_csrf = login_res.json()["csrf_token"]

        index_html = lori_client.get("/").text
        assert "DEVELOPMENT / TEST MODE" in index_html
        assert "TEST MODE" in index_html
        assert "Pixel 6 (Simulated)" in index_html
        assert "dev-splash-modal" in index_html

        health = lori_client.get("/health/status")
        assert health.status_code == 200
        assert health.json()["status"] == "pass"

        send_res = lori_client.post(
            "/api/messages/",
            headers={"X-CSRF-Token": lori_csrf},
            json={"recipient": "(929) 555-9090", "body": "Testing dev mode"},
        )
        assert send_res.status_code == 200
        assert called_real_gateway is False

        # Wait briefly for background simulated delivery + '[Simulated Reply]' echo
        deadline = time.time() + 3.0
        msgs = []
        while time.time() < deadline:
            msgs = lori_client.get("/api/threads/+19295559090/messages").json()["items"]
            if len(msgs) >= 2 and msgs[0]["status"] == "delivered":
                break
            time.sleep(0.05)

        assert len(msgs) == 2
        assert msgs[0]["direction"] == "outbound"
        assert msgs[0]["status"] == "delivered"
        assert msgs[1]["direction"] == "inbound"
        assert msgs[1]["body"] == "[Simulated Reply] Testing dev mode"

        unread = lori_client.get("/api/threads?status=unread").json()
        assert unread["unread_threads_count"] >= 1


def test_production_auto_webhook_registration_avoids_duplicates(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV_DEV", False)
    monkeypatch.setattr(settings, "SERVER_URL", "https://sms.clinic.internal/")

    existing_hooks = [
        {"id": "existing-1", "event": "sms:received", "url": "https://sms.clinic.internal/webhook/inbound"},
        {"id": "existing-2", "event": "system:ping", "url": "https://sms.clinic.internal/health"},
        {"id": "other-app", "event": "sms:received", "url": "https://other.example/hook"},
    ]
    registered_calls = []

    async def fake_list(*args, **kwargs):
        return existing_hooks

    async def fake_register(wh_id, event, target_url, *args, **kwargs):
        registered_calls.append((wh_id, event, target_url))
        return True

    monkeypatch.setattr(gateway_client, "list_gateway_webhooks", fake_list)
    monkeypatch.setattr(gateway_client, "register_gateway_webhook", fake_register)

    res = asyncio.run(gateway_client.ensure_gateway_webhooks_registered())
    assert res["skipped"] is False
    assert res["already_registered"] == 2
    assert res["registered"] == 6
    assert res["failed"] == 0
    assert all(call[1] not in ("sms:received", "system:ping") for call in registered_calls)

    # Skips completely when APP_ENV_DEV=True
    monkeypatch.setattr(settings, "APP_ENV_DEV", True)
    dev_res = asyncio.run(gateway_client.ensure_gateway_webhooks_registered())
    assert dev_res["skipped"] is True
    assert dev_res["reason"] == "dev_mode"


def test_manage_webhooks_cli_list_and_clear():
    deleted_ids = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/webhooks":
            return httpx.Response(
                200,
                json=[
                    {"id": "wh-1", "event": "sms:received", "url": "https://old.local/webhook/inbound"},
                    {"id": "wh-2", "event": "sms:sent", "url": "https://old.local/webhook/status"},
                ],
            )
        if request.method == "DELETE" and request.url.path.startswith("/webhooks/"):
            deleted_ids.append(request.url.path.split("/")[-1])
            return httpx.Response(204)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        hooks = list_webhooks_sync("http://192.168.1.50:8080", "u", "p", client=client)
        assert len(hooks) == 2

        result = clear_webhooks_sync("http://192.168.1.50:8080", "u", "p", client=client)
        assert result["found"] == 2
        assert result["deleted"] == ["wh-1", "wh-2"]
        assert result["failed"] == []
        assert deleted_ids == ["wh-1", "wh-2"]


def test_collapsed_sidebar_keeps_chat_pane_full_width():
    root = Path(__file__).resolve().parent.parent
    chat_css = (root / "static" / "css" / "chat.css").read_text(encoding="utf-8")
    app_js = (root / "static" / "js" / "app.js").read_text(encoding="utf-8")

    assert "grid-template-columns: 0" not in chat_css

    media_idx = chat_css.rfind("@media (max-width: 560px)")
    collapsed_idx = chat_css.rfind(".workspace.sidebar-collapsed {")
    assert media_idx != -1
    assert collapsed_idx > media_idx
    assert "grid-template-columns: minmax(0, 1fr);" in chat_css[collapsed_idx:]

    assert app_js.count("markUnreadBtn.addEventListener") == 1
