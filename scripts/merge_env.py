import argparse
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set


@dataclass
class EnvEntry:
    key: str
    default: str
    comments: List[str]


def parse_env_example(path: Path) -> List[EnvEntry]:
    """Parses variables and their preceding description comments from .env.example."""
    entries: List[EnvEntry] = []
    pending_comments: List[str] = []

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            pending_comments = []
            continue
        if line.startswith("#"):
            # Skip decorative divider lines
            if not set(line.lstrip("# ").strip()) <= {"="}:
                pending_comments.append(raw_line.rstrip())
            continue
        if "=" in line:
            key, default_val = line.split("=", 1)
            key = key.strip()
            if key:
                entries.append(
                    EnvEntry(
                        key=key,
                        default=default_val.strip(),
                        comments=list(pending_comments),
                    )
                )
            pending_comments = []

    return entries


def parse_existing_keys(path: Path) -> Set[str]:
    """Returns the set of variable names already defined in an existing .env file."""
    keys: Set[str] = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if key:
            keys.add(key)
    return keys


def _interactive_prompt(entry: EnvEntry) -> str:
    print("")
    for comment in entry.comments:
        print(f"  {comment}")
    prompt = f"Enter value for {entry.key} [{entry.default}]: "
    answer = input(prompt)
    return answer if answer != "" else entry.default


def _chmod_private(path: Path) -> None:
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def merge_env_files(
    example_path: Path,
    env_path: Path,
    *,
    prompt_fn: Optional[Callable[[EnvEntry], str]] = None,
    non_interactive: bool = False,
) -> Dict[str, Any] if False else Dict[str, object]:
    """
    Merges newly added keys from .env.example into .env without altering
    existing values, creating a timestamped backup before writing.
    """
    if not example_path.is_file():
        raise FileNotFoundError(f"Example env file not found: {example_path}")

    example_entries = parse_env_example(example_path)

    if not env_path.is_file():
        shutil.copy2(example_path, env_path)
        _chmod_private(env_path)
        return {
            "changed": True,
            "created": True,
            "added": [e.key for e in example_entries],
            "backup": None,
        }

    existing_keys = parse_existing_keys(env_path)
    missing = [e for e in example_entries if e.key not in existing_keys]
    if not missing:
        return {
            "changed": False,
            "created": False,
            "added": [],
            "backup": None,
        }

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = env_path.parent / f"{env_path.name}.bak.{stamp}"
    shutil.copy2(env_path, backup_path)

    resolver = prompt_fn or ((lambda e: e.default) if non_interactive else _interactive_prompt)

    new_lines: List[str] = []
    date_str = datetime.now(timezone.utc).date().isoformat()
    new_lines.append("")
    new_lines.append(f"# Added from {example_path.name} ({date_str})")
    added_keys: List[str] = []

    for entry in missing:
        value = resolver(entry)
        for comment in entry.comments:
            new_lines.append(comment)
        new_lines.append(f"{entry.key}={value}")
        added_keys.append(entry.key)

    existing_text = env_path.read_text(encoding="utf-8").rstrip("\r\n")
    merged_text = existing_text + "\n" + "\n".join(new_lines) + "\n"
    env_path.write_text(merged_text, encoding="utf-8", newline="\n")
    _chmod_private(env_path)

    return {
        "changed": True,
        "created": False,
        "added": added_keys,
        "backup": str(backup_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Merge new variables from .env.example into .env safely."
    )
    parser.add_argument("--example", default=".env.example", help="Path to .env.example")
    parser.add_argument("--env", default=".env", help="Path to active .env")
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Use default values from .env.example without prompting.",
    )
    args = parser.parse_args()

    result = merge_env_files(
        Path(args.example),
        Path(args.env),
        non_interactive=args.non_interactive,
    )
    if not result["changed"]:
        print("No new variables in .env.example. Existing .env left unchanged.")
        return 0

    if result["created"]:
        print(f"Created {args.env} from {args.example} (permissions 0600).")
    else:
        print(f"Backup saved to: {result['backup']}")
        print(f"Added {len(result['added'])} new variable(s): {', '.join(result['added'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
