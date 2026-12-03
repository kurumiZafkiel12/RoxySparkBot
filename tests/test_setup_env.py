from __future__ import annotations

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from scripts.setup_env import PROJECT_ROOT, build_env_content, validate_bot_token, write_env_file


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


def test_container_backup_uses_configured_path_and_includes_wal(tmp_path, monkeypatch):
    source = tmp_path / "custom name.db"
    monkeypatch.setenv("DB_PATH", source.name)
    backup_script = PROJECT_ROOT / "scripts" / "backup_sqlite.py"
    with closing(sqlite3.connect(source)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE messages (value INTEGER)")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute("INSERT INTO messages VALUES (42)")
        connection.commit()
        assert source.with_suffix(".db-wal").stat().st_size > 0

        result = subprocess.run(
            [sys.executable, "-"], cwd=tmp_path, input=backup_script.read_bytes(),
            capture_output=True, check=True,
        )
        snapshot = tmp_path / "snapshot.db"
        snapshot.write_bytes(result.stdout)
    with closing(sqlite3.connect(snapshot)) as restored:
        assert restored.execute("SELECT value FROM messages").fetchall() == [(42,)]
