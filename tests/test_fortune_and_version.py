from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from aiogram.enums import ChatMemberStatus
from bot.db import StatsRepo
from bot.handlers.common import GROUP_HOME_TEXT, PRIVATE_HOME_TEXT
from bot.handlers.stats import check_bot_group_visibility_warning
from bot.services.avatar_cache import AvatarCache
from bot.services.fortune_service import format_fortune_html, generate_daily_fortune
from bot.services.stats_service import StatsService
from bot.services.tokenizer import Tokenizer
from bot.version import (
    __version__,
    extract_version_from_source,
    format_version_html,
    parse_version_tuple,
)


def test_version_starts_at_0_0_1_and_formats_changelog():
    assert __version__ == "0.0.9"
    assert parse_version_tuple("0.0.9") < parse_version_tuple("0.1.0")
    assert extract_version_from_source('__version__ = "0.1.0"\n') == "0.1.0"

    html_text = format_version_html(remote_version="0.0.9")
    assert "v0.0.9" in html_text
    assert "当前已是最新版本" in html_text
    assert "满 10 进一" in html_text

    newer_html = format_version_html(remote_version="0.1.0")
    assert "检测到新版本" in newer_html and "v0.1.0" in newer_html

    # 开始菜单只标名称，不带版本号标识
    assert __version__ not in PRIVATE_HOME_TEXT
    assert __version__ not in GROUP_HOME_TEXT


async def test_group_visibility_warning():
    class _PrivacyOnMemberBot:
        async def get_me(self):
            return SimpleNamespace(id=1, can_read_all_group_messages=False)

        async def get_chat_member(self, cid, uid):
            return SimpleNamespace(status=ChatMemberStatus.MEMBER)

    class _PrivacyOffMemberBot:
        async def get_me(self):
            return SimpleNamespace(id=1, can_read_all_group_messages=True)

        async def get_chat_member(self, cid, uid):
            return SimpleNamespace(status=ChatMemberStatus.MEMBER)

    warn = await check_bot_group_visibility_warning(_PrivacyOnMemberBot(), -1001)
    assert "Group Privacy" in warn
    assert await check_bot_group_visibility_warning(_PrivacyOffMemberBot(), -1001) == ""


async def test_avatar_cache_refreshes_immediately_when_avatar_changes(tmp_path: Path):
    cache = AvatarCache(tmp_path)
    state = {"file_id": "fid_v1", "unique_id": "uniq_v1", "bytes": b"avatar-v1"}
    downloads = []

    class _FakeBot:
        async def get_chat(self, user_id: int):
            return SimpleNamespace(
                photo=SimpleNamespace(
                    big_file_id=state["file_id"],
                    big_file_unique_id=state["unique_id"],
                )
            )

        async def download(self, file_id: str, destination):
            downloads.append(file_id)
            destination.write(state["bytes"])

    bot = _FakeBot()
    # 首次下载
    b1 = await cache.get_avatar_bytes(bot, 42)
    assert b1 == b"avatar-v1"
    assert downloads == ["fid_v1"]

    # 未换头像直接命中本地缓存
    b2 = await cache.get_avatar_bytes(bot, 42)
    assert b2 == b"avatar-v1"
    assert downloads == ["fid_v1"]

    # 换头像后 file_unique_id 变化，应立即下载新图并删除旧缓存
    state.update({"file_id": "fid_v2", "unique_id": "uniq_v2", "bytes": b"avatar-v2"})
    b3 = await cache.get_avatar_bytes(bot, 42)
    assert b3 == b"avatar-v2"
    assert downloads == ["fid_v1", "fid_v2"]
    assert not (tmp_path / "42_uniq_v1.jpg").exists()
    assert (tmp_path / "42_uniq_v2.jpg").is_file()


async def test_record_group_activity_counts_short_and_media_messages(stats_repo: StatsRepo):
    svc = StatsService(stats_repo, Tokenizer())
    now = datetime(2026, 12, 3, 22, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

    assert await svc.record_group_activity(
        chat_id=-10077, user_id=7, display_name="狂三", username="", text="好", now=now
    )
    assert await svc.record_group_activity(
        chat_id=-10077, user_id=7, display_name="狂三", username="", text="", now=now
    )
    assert not await svc.record_group_activity(
        chat_id=-10077, user_id=7, display_name="狂三", username="", text="/wc", now=now
    )

    entries, total = await svc.get_ranking(-10077, period="today", now=now)
    assert total == 2
    assert len(entries) == 1 and entries[0].msg_count == 2


def test_daily_fortune_is_deterministic_per_user_per_day():
    tz = ZoneInfo("Asia/Shanghai")
    day1_morning = datetime(2026, 12, 3, 8, 0, tzinfo=tz)
    day1_night = datetime(2026, 12, 3, 23, 59, tzinfo=tz)
    day2 = datetime(2026, 12, 4, 0, 1, tzinfo=tz)

    r1 = generate_daily_fortune(12345, now=day1_morning)
    r2 = generate_daily_fortune(12345, now=day1_night)
    r3 = generate_daily_fortune(12345, now=day2)
    r_other = generate_daily_fortune(54321, now=day1_morning)

    assert r1 == r2
    assert r1.date_str == "2026-12-03"
    assert r3.date_str == "2026-12-04"
    assert 15 <= r1.score <= 100
    assert r1.good_items[0] != r1.good_items[1]
    assert r1.bad_items[0] != r1.bad_items[1]
    assert 1 <= r1.lucky_number <= 99
    assert r1 != r_other or r1.quote == r_other.quote

    rendered = format_fortune_html("狂三<test>", r1)
    assert "狂三&lt;test&gt;" in rendered
    assert r1.level in rendered
    assert "今日宜" in rendered and "今日忌" in rendered
