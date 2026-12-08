import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings
from services.gateway_client import normalize_gateway_url


def list_webhooks_sync(
    base_url: str,
    login: str,
    password: str,
    client: Optional[httpx.Client] = None,
) -> List[Dict[str, Any]]:
    """Fetches all registered webhooks from the Pixel 6 Android SMS Gateway."""
    auth = httpx.BasicAuth(login, password)
    if client is not None:
        resp = client.get(f"{base_url}/webhooks", auth=auth)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []

    with httpx.Client(timeout=10.0) as local_client:
        resp = local_client.get(f"{base_url}/webhooks", auth=auth)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []


def clear_webhooks_sync(
    base_url: str,
    login: str,
    password: str,
    client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """Lists all registered webhooks and deletes each one by ID."""
    hooks = list_webhooks_sync(base_url, login, password, client=client)
    deleted: List[str] = []
    failed: List[str] = []
    auth = httpx.BasicAuth(login, password)

    def _delete_one(c: httpx.Client, wh_id: str) -> bool:
        r = c.delete(f"{base_url}/webhooks/{wh_id}", auth=auth)
        return r.status_code in (200, 202, 204)

    if client is not None:
        for item in hooks:
            wh_id = str(item.get("id", "")).strip()
            if not wh_id:
                continue
            if _delete_one(client, wh_id):
                deleted.append(wh_id)
            else:
                failed.append(wh_id)
    else:
        with httpx.Client(timeout=10.0) as local_client:
            for item in hooks:
                wh_id = str(item.get("id", "")).strip()
                if not wh_id:
                    continue
                if _delete_one(local_client, wh_id):
                    deleted.append(wh_id)
                else:
                    failed.append(wh_id)

    return {"found": len(hooks), "deleted": deleted, "failed": failed}


def _print_webhooks(hooks: List[Dict[str, Any]]) -> None:
    if not hooks:
        print("No webhooks registered on Pixel 6.")
        return
    print(f"Found {len(hooks)} registered webhook(s):")
    for idx, item in enumerate(hooks, start=1):
        wh_id = item.get("id", "<no-id>")
        event = item.get("event", "<no-event>")
        url = item.get("url", "<no-url>")
        print(f"  {idx}. id={wh_id} | event={event} | url={url}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Supervised Pixel 6 webhook inspection and cleanup utility."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name, help_text in (
        ("list", "List all webhooks currently registered on the Pixel 6."),
        ("clear", "List and delete all registered webhooks on the Pixel 6 one by one."),
    ):
        p = sub.add_parser(cmd_name, help=help_text)
        p.add_argument(
            "--pixel",
            default=settings.SMS_API_URL,
            help="Pixel 6 IP address or URL (defaults to SMS_API_URL in .env).",
        )
        p.add_argument(
            "--port",
            type=int,
            default=8080,
            help="Port to use when --pixel is a bare IP/hostname (default: 8080).",
        )
        p.add_argument("--login", default=settings.SMS_API_LOGIN, help="Gateway Basic Auth login.")
        p.add_argument("--password", default=settings.SMS_API_PASS, help="Gateway Basic Auth password.")
        if cmd_name == "clear":
            p.add_argument("--yes", action="store_true", help="Skip confirmation prompt.")

    return parser


def main() -> int:
    args = build_parser().parse_args()
    base_url = normalize_gateway_url(args.pixel, default_port=args.port)
    if not base_url:
        print("Error: Pixel 6 IP or URL is required (--pixel or SMS_API_URL in .env).", file=sys.stderr)
        return 1

    try:
        hooks = list_webhooks_sync(base_url, args.login, args.password)
    except Exception as exc:
        print(f"Error connecting to Pixel 6 at {base_url}: {exc}", file=sys.stderr)
        return 1

    _print_webhooks(hooks)
    if args.command == "list" or not hooks:
        return 0

    if not args.yes:
        confirm = input(f"Type 'yes' to delete all {len(hooks)} webhook(s) from {base_url}: ").strip()
        if confirm.lower() != "yes":
            print("Aborted. No webhooks were deleted.")
            return 0

    result = clear_webhooks_sync(base_url, args.login, args.password)
    print(f"Deleted: {len(result['deleted'])}, Failed: {len(result['failed'])}")
    if result["failed"]:
        print(f"Failed IDs: {', '.join(result['failed'])}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
