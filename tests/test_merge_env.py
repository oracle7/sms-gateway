from pathlib import Path

from scripts.merge_env import merge_env_files, parse_env_example


def test_parse_env_example_extracts_comments_and_defaults(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text(
        "# ==========\n"
        "# Mode setting\n"
        "APP_ENV_DEV=false\n\n"
        "# Server URL\n"
        "SERVER_URL=https://sms.clinic.internal\n",
        encoding="utf-8",
    )
    entries = parse_env_example(example)
    assert [e.key for e in entries] == ["APP_ENV_DEV", "SERVER_URL"]
    assert entries[0].default == "false"
    assert entries[0].comments == ["# Mode setting"]
    assert entries[1].default == "https://sms.clinic.internal"


def test_merge_env_preserves_existing_special_chars_and_prompts_only_missing(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text(
        "SMS_API_PASS=changeme\n"
        "# Enable dev simulator\n"
        "APP_ENV_DEV=false\n"
        "# Delay in seconds\n"
        "DEV_ECHO_DELAY_SECONDS=5\n",
        encoding="utf-8",
    )

    env_file = tmp_path / ".env"
    original_secret = "P@ss$w0rd/with&special=chars!"
    env_file.write_text(f"SMS_API_PASS={original_secret}\n", encoding="utf-8")

    prompted_keys = []

    def fake_prompt(entry):
        prompted_keys.append(entry.key)
        if entry.key == "APP_ENV_DEV":
            return "true"
        return entry.default

    res = merge_env_files(example, env_file, prompt_fn=fake_prompt)
    assert res["changed"] is True
    assert prompted_keys == ["APP_ENV_DEV", "DEV_ECHO_DELAY_SECONDS"]
    assert Path(res["backup"]).is_file()

    merged_text = env_file.read_text(encoding="utf-8")
    assert f"SMS_API_PASS={original_secret}" in merged_text
    assert "APP_ENV_DEV=true" in merged_text
    assert "DEV_ECHO_DELAY_SECONDS=5" in merged_text

    # Second run must be a no-op
    res2 = merge_env_files(example, env_file, prompt_fn=fake_prompt)
    assert res2["changed"] is False
    assert res2["added"] == []


def test_shell_scripts_use_unix_lf_line_endings():
    root = Path(__file__).resolve().parent.parent
    for name in ("gw-update.sh", "start_app.sh"):
        raw = (root / name).read_bytes()
        assert b"\r" not in raw, f"{name} must use LF line endings, found CR"
        assert raw.startswith(b"#!/")
