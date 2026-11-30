import hashlib
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
_BOOT_TOKEN = secrets.token_hex(3)


def _read_git_build_info() -> tuple[int, str]:
    """Reads commit count and latest commit ISO date from git, with safe fallback."""
    fallback_date = datetime.now(timezone.utc).date().isoformat()
    try:
        count_proc = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        date_proc = subprocess.run(
            ["git", "log", "-1", "--format=%cs"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        build_num = int(count_proc.stdout.strip())
        build_date = date_proc.stdout.strip() or fallback_date
        return build_num, build_date
    except Exception:
        return 1, fallback_date


def _compute_assets_hash() -> str:
    """Computes a short hash over static/ and templates/ so asset edits rotate BUILD_ID."""
    h = hashlib.sha256()
    for folder in ("static", "templates"):
        root = BASE_DIR / folder
        if not root.exists():
            continue
        for file_path in sorted(p for p in root.rglob("*") if p.is_file()):
            if file_path.suffix in {".css", ".js", ".html"}:
                h.update(str(file_path.relative_to(BASE_DIR)).encode("utf-8"))
                h.update(file_path.read_bytes())
    return h.hexdigest()[:8]


BUILD_NUMBER, BUILD_DATE = _read_git_build_info()
APP_VERSION = f"Build {BUILD_NUMBER} · {BUILD_DATE}"
BUILD_ID = f"b{BUILD_NUMBER}-{_compute_assets_hash()}-{_BOOT_TOKEN}"
