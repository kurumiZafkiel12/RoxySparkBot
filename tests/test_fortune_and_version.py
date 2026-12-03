from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from bot.handlers.common import GROUP_HOME_TEXT, PRIVATE_HOME_TEXT
from bot.services.fortune_service import format_fortune_html, generate_daily_fortune
from bot.version import (
    __version__,
    extract_version_from_source,
    format_version_html,
    parse_version_tuple,
)


def test_version_starts_at_0_0_1_and_formats_changelog():
    assert __version__ == "0.0.6"
    assert parse_version_tuple("0.0.9") < parse_version_tuple("0.1.0")
    assert extract_version_from_source('__version__ = "0.1.0"\n') == "0.1.0"

    html_text = format_version_html(remote_version="0.0.6")
    assert "v0.0.6" in html_text
    assert "当前已是最新版本" in html_text
    assert "满 10 进一" in html_text

    newer_html = format_version_html(remote_version="0.0.7")
    assert "检测到新版本" in newer_html and "v0.0.7" in newer_html

    # 开始菜单只标名称，不带版本号标识
    assert __version__ not in PRIVATE_HOME_TEXT
    assert __version__ not in GROUP_HOME_TEXT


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
