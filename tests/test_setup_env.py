from __future__ import annotations

from pathlib import Path

from scripts.setup_env import build_env_content, validate_bot_token, write_env_file


def test_validate_bot_token():
    assert validate_bot_token("123456789:AAH_valid_token_string_1234567890") is True
    assert validate_bot_token("not-a-token") is False
    assert validate_bot_token("123:short") is False


def test_build_and_write_env(tmp_path: Path):
    env_file = tmp_path / ".env"
    content = build_env_content(
        bot_token="123456789:AAH_valid_token_string_1234567890",
        default_timezone="Asia/Tokyo",
        word_retention_days=60,
        render_concurrency=2,
        log_level="debug",
    )
    write_env_file(env_file, content)
    text = env_file.read_text(encoding="utf-8")
    assert "BOT_TOKEN=123456789:AAH_valid_token_string_1234567890" in text
    assert "DEFAULT_TIMEZONE=Asia/Tokyo" in text
    assert "WORD_RETENTION_DAYS=60" in text
    assert "LOG_LEVEL=DEBUG" in text
