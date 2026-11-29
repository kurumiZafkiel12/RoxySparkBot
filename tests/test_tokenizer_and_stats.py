from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from bot.db import StatsRepo
from bot.services.stats_service import StatsService
from bot.services.tokenizer import Tokenizer


def test_tokenizer_filters_noise_and_stopwords():
    tok = Tokenizer()
    assert tok.is_eligible_message("/rank") is False
    assert tok.is_eligible_message("123456") is False
    assert tok.is_eligible_message("a") is False
    assert tok.is_eligible_message("今天群里讨论爆裂魔法") is True

    words = tok.tokenize("哈哈哈 的 了 12345 https://example.com @user 今天群里讨论爆裂魔法和机器人开发")
    assert "哈哈哈" not in words
    assert "的" not in words
    assert "12345" not in words
    assert "example" not in words
    assert any(w in words for w in ("爆裂", "魔法", "机器人", "开发"))


async def test_stats_service_ranking_and_recent_window(stats_repo: StatsRepo):
    tz = ZoneInfo("Asia/Shanghai")
    svc = StatsService(stats_repo, Tokenizer(), default_timezone="Asia/Shanghai")

    d1 = datetime(2026, 11, 28, 12, 0, tzinfo=tz)
    d2 = datetime(2026, 11, 30, 14, 0, tzinfo=tz)

    assert await svc.record_text_message(
        chat_id=-1009,
        user_id=1,
        display_name="惠惠",
        username="megumin",
        text="今天也要释放最强的爆裂魔法！",
        now=d1,
    )
    assert await svc.record_text_message(
        chat_id=-1009,
        user_id=1,
        display_name="惠惠",
        username="megumin",
        text="爆裂魔法天下第一，群友一起来玩",
        now=d2,
    )
    assert await svc.record_text_message(
        chat_id=-1009,
        user_id=2,
        display_name="和真",
        username="kazuma",
        text="今晚群抽奖记得参加",
        now=d2,
    )
    # 命令消息不统计
    assert not await svc.record_text_message(
        chat_id=-1009,
        user_id=2,
        display_name="和真",
        username="kazuma",
        text="/wc",
        now=d2,
    )

    today_entries, today_total = await svc.get_ranking(-1009, "today", now=d2)
    assert today_total == 2
    assert len(today_entries) == 2

    all_entries, all_total = await svc.get_ranking(-1009, "all", now=d2)
    assert all_total == 3
    assert all_entries[0].user_id == 1
    assert all_entries[0].msg_count == 2

    recent_3d = await svc.get_user_recent_msg_count(-1009, 1, days=3, now=d2)
    assert recent_3d == 2

    recent_1d = await svc.get_user_recent_msg_count(-1009, 1, days=1, now=d2)
    assert recent_1d == 1

    html_text = await svc.format_ranking_html(-1009, "all", chat_title="红魔村", now=d2)
    assert "红魔村" in html_text
    assert "惠惠" in html_text
    assert "66.7%" in html_text


async def test_per_chat_custom_stopwords(stats_repo: StatsRepo):
    tz = ZoneInfo("Asia/Shanghai")
    svc = StatsService(stats_repo, Tokenizer(), default_timezone="Asia/Shanghai")
    now = datetime(2026, 11, 30, 18, 0, tzinfo=tz)

    await svc.record_text_message(
        chat_id=-2001,
        user_id=1,
        display_name="惠惠",
        username="megumin",
        text="每日签到 爆裂魔法",
        now=now,
    )
    freqs_before, _, _ = await svc.get_wordcloud_data(-2001, "today", now=now)
    assert "签到" in freqs_before

    assert await stats_repo.add_chat_stopword(-2001, "签到") is True
    assert await stats_repo.add_chat_stopword(-2001, "签到") is False
    freqs_after, _, _ = await svc.get_wordcloud_data(-2001, "today", now=now)
    assert "签到" not in freqs_after
    assert await stats_repo.remove_chat_stopword(-2001, "签到") is True
