import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx

from config import settings
from database import utc_now

logger = logging.getLogger("uvicorn.error")

latest_health_state: Dict[str, Any] = {
    "status": "unknown",
    "battery_level": "--",
    "is_charging": False,
    "last_updated_at": None,
}

REQUIRED_WEBHOOKS: List[Tuple[str, str, str]] = [
    ("smsgw-v3-sms-received", "sms:received", "/webhook/inbound"),
    ("smsgw-v3-mms-received", "mms:received", "/webhook/inbound"),
    ("smsgw-v3-mms-downloaded", "mms:downloaded", "/webhook/inbound"),
    ("smsgw-v3-sms-sent", "sms:sent", "/webhook/status"),
    ("smsgw-v3-sms-delivered", "sms:delivered", "/webhook/status"),
    ("smsgw-v3-sms-failed", "sms:failed", "/webhook/status"),
    ("smsgw-v3-sms-cancelled", "sms:cancelled", "/webhook/status"),
    ("smsgw-v3-system-ping", "system:ping", "/health"),
]


def normalize_gateway_url(ip_or_url: str, default_port: int = 8080) -> str:
    """Normalizes a Pixel 6 IP address or base URL into http(s)://host:port."""
    raw = (ip_or_url or "").strip().rstrip("/")
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        return raw
    if ":" in raw and not raw.startswith("["):
        return f"http://{raw}"
    return f"http://{raw}:{default_port}"


def parse_health_object(health_data: dict) -> dict:
    """Extracts normalized status and battery metrics from a gateway health payload."""
    status = health_data.get("status", "unknown")
    checks = health_data.get("checks", {})

    battery_level = checks.get("battery:level", {}).get("observedValue", "--")
    charging_val = checks.get("battery:charging", {}).get("observedValue", 0)

    if isinstance(charging_val, bool):
        is_charging = charging_val
    else:
        is_charging = isinstance(charging_val, (int, float)) and charging_val > 0

    return {
        "status": status,
        "battery_level": battery_level,
        "is_charging": is_charging,
        "last_updated_at": utc_now().isoformat(),
    }


def update_cached_health(parsed: dict) -> dict:
    latest_health_state.update(parsed)
    return dict(latest_health_state)


async def fetch_gateway_health() -> Optional[dict]:
    """Actively polls the Pixel 6 SMS Gateway /health endpoint."""
    url = f"{settings.SMS_API_URL.rstrip('/')}/health"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            auth = httpx.BasicAuth(settings.SMS_API_LOGIN, settings.SMS_API_PASS)
            resp = await client.get(url, auth=auth)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and ("checks" in data or "status" in data):
                    return update_cached_health(parse_health_object(data))
    except Exception as exc:
        logger.warning(f"Failed to poll Android gateway health at {url}: {exc}")
    return None


async def send_sms_to_gateway(recipient_e164: str, body: str) -> Optional[str]:
    """
    Sends an outbound SMS via the Pixel 6 Android SMS Gateway API.
    Returns the gateway's native message ID when present, or raises httpx / RuntimeError.
    """
    url = f"{settings.SMS_API_URL.rstrip('/')}/messages"
    payload = {
        "phoneNumbers": [recipient_e164],
        "message": body,
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        auth = httpx.BasicAuth(settings.SMS_API_LOGIN, settings.SMS_API_PASS)
        response = await client.post(url, auth=auth, json=payload)
        if response.status_code not in (200, 201, 202, 204):
            logger.error(f"Gateway rejected SMS ({response.status_code}): {response.text}")
            raise RuntimeError(f"Android gateway rejected request ({response.status_code})")
        try:
            data = response.json()
            msg_id = data.get("id")
            return str(msg_id) if msg_id else None
        except Exception:
            return None


async def list_gateway_webhooks(
    api_url: Optional[str] = None,
    login: Optional[str] = None,
    password: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Queries GET /webhooks on the Android SMS Gateway."""
    base = normalize_gateway_url(api_url or settings.SMS_API_URL)
    auth = httpx.BasicAuth(
        login if login is not None else settings.SMS_API_LOGIN,
        password if password is not None else settings.SMS_API_PASS,
    )
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.get(f"{base}/webhooks", auth=auth)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []


async def register_gateway_webhook(
    webhook_id: str,
    event: str,
    target_url: str,
    api_url: Optional[str] = None,
    login: Optional[str] = None,
    password: Optional[str] = None,
) -> bool:
    """Registers a single webhook via POST /webhooks on the Android SMS Gateway."""
    base = normalize_gateway_url(api_url or settings.SMS_API_URL)
    auth = httpx.BasicAuth(
        login if login is not None else settings.SMS_API_LOGIN,
        password if password is not None else settings.SMS_API_PASS,
    )
    payload = {"id": webhook_id, "event": event, "url": target_url}
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.post(f"{base}/webhooks", auth=auth, json=payload)
        return resp.status_code in (200, 201, 202, 204)


async def delete_gateway_webhook(
    webhook_id: str,
    api_url: Optional[str] = None,
    login: Optional[str] = None,
    password: Optional[str] = None,
) -> bool:
    """Deletes a single registered webhook via DELETE /webhooks/{id}."""
    base = normalize_gateway_url(api_url or settings.SMS_API_URL)
    auth = httpx.BasicAuth(
        login if login is not None else settings.SMS_API_LOGIN,
        password if password is not None else settings.SMS_API_PASS,
    )
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.delete(f"{base}/webhooks/{webhook_id}", auth=auth)
        return resp.status_code in (200, 202, 204)


async def ensure_gateway_webhooks_registered() -> Dict[str, Any]:
    """
    In production mode, checks existing Pixel 6 webhooks and registers only missing
    events using deterministic IDs so restarts never create duplicates.
    """
    if settings.APP_ENV_DEV:
        return {"skipped": True, "reason": "dev_mode"}

    server_base = settings.SERVER_URL.strip().rstrip("/")
    if not server_base:
        logger.warning("SERVER_URL is not set; skipping automatic Pixel 6 webhook registration.")
        return {"skipped": True, "reason": "missing_server_url"}

    try:
        existing = await list_gateway_webhooks()
    except Exception as exc:
        logger.warning(f"Could not query Pixel 6 webhooks at startup: {exc}")
        return {"skipped": True, "reason": "gateway_unreachable"}

    existing_pairs = {
        (str(item.get("event", "")).strip(), str(item.get("url", "")).strip().rstrip("/"))
        for item in existing
        if isinstance(item, dict)
    }

    already_registered = 0
    registered = 0
    failed = 0

    for wh_id, event, path in REQUIRED_WEBHOOKS:
        target_url = f"{server_base}{path}"
        if (event, target_url.rstrip("/")) in existing_pairs:
            already_registered += 1
            continue
        try:
            ok = await register_gateway_webhook(wh_id, event, target_url)
            if ok:
                registered += 1
            else:
                failed += 1
                logger.warning(f"Pixel 6 rejected webhook registration for {event} -> {target_url}")
        except Exception as exc:
            failed += 1
            logger.warning(f"Failed registering webhook {event} -> {target_url}: {exc}")

    logger.info(
        f"Pixel 6 webhook sync complete: registered={registered}, already_present={already_registered}, failed={failed}"
    )
    return {
        "skipped": False,
        "registered": registered,
        "already_registered": already_registered,
        "failed": failed,
    }
