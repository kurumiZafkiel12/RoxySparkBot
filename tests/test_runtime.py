from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import main
from bot.config import Config


def test_invalid_timezone_is_rejected_before_startup(monkeypatch):
    monkeypatch.setenv("DEFAULT_TIMEZONE", "Invalid/Zone")
    with pytest.raises(ValueError, match="DEFAULT_TIMEZONE"):
        Config.from_env(require_token=False)


async def test_scheduled_wordcloud_sends_ranking_without_words(db, stats_repo, tmp_path, monkeypatch):
    chat_id = -10042
    await stats_repo.record_message(chat_id, 101, "媒体发送者", "", "2026-12-03", [])
    config = Config("123:TEST", db.db_path, tmp_path / "avatars")
    monkeypatch.setattr(main.Config, "from_env", lambda **kwargs: config)
    bot = SimpleNamespace(
        send_message=AsyncMock(),
        send_photo=AsyncMock(),
        set_my_commands=AsyncMock(),
        session=SimpleNamespace(close=AsyncMock()),
    )
    monkeypatch.setattr(main, "Bot", lambda **kwargs: bot)
    monkeypatch.setattr(main.Dispatcher, "start_polling", AsyncMock())

    class Scheduler:
        def __init__(self, **kwargs):
            self.send_report = kwargs["on_send_scheduled_report"]

        def start(self):
            pass

        async def restore_all_jobs(self):
            await self.send_report(chat_id, "all")
            await self.send_report(chat_id - 1, "all")
            return {}

        def shutdown(self):
            pass

    monkeypatch.setattr(main, "SchedulerManager", Scheduler)
    await main.run_bot()

    bot.send_message.assert_awaited_once()
    assert bot.send_message.call_args.kwargs["chat_id"] == chat_id
    assert "媒体发送者" in bot.send_message.call_args.kwargs["text"]
    bot.send_photo.assert_not_called()
    bot.session.close.assert_awaited_once()
