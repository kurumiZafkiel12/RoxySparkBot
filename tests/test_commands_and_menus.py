from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from aiogram.enums import ChatMemberStatus

from bot.db import StatsRepo
from bot.handlers.common import build_group_home_keyboard, build_private_home_keyboard
from bot.handlers.lottery import build_private_lottery_hub_keyboard
from bot.handlers.stats import (
    build_rank_keyboard,
    build_schedule_keyboard,
    build_stopwords_keyboard,
    build_wc_keyboard,
    create_stats_router,
    format_schedule_status,
)
from bot.main import build_group_commands, build_private_commands
from bot.services.stats_service import StatsService
from bot.services.tokenizer import Tokenizer


async def test_stopword_button_removes_full_unicode_word(stats_repo):
    chat_id = -1001234567890
    prefix = "屏" * 20
    word = prefix + "🚫" * 12
    await stats_repo.add_chat_stopword(chat_id, prefix)
    await stats_repo.add_chat_stopword(chat_id, word)
    keyboard = build_stopwords_keyboard(chat_id, [word])
    payload = keyboard.inline_keyboard[0][0].callback_data
    assert len(payload.encode("utf-8")) <= 64

    router = create_stats_router(StatsService(stats_repo, Tokenizer()), None, None, None)
    remove = next(
        handler.callback for handler in router.callback_query.handlers
        if handler.callback.__name__ == "cb_stopword_del"
    )
    bot = SimpleNamespace(get_chat_member=AsyncMock(
        return_value=SimpleNamespace(status=ChatMemberStatus.ADMINISTRATOR),
    ))
    callback = SimpleNamespace(
        data=f"sw_del:{chat_id}:{prefix}",
        message=SimpleNamespace(edit_text=AsyncMock()),
        from_user=SimpleNamespace(id=10),
        answer=AsyncMock(),
    )
    await remove(callback, bot)
    assert await stats_repo.list_chat_stopwords(chat_id) == {prefix, word}
    callback.data = payload
    await remove(callback, bot)
    assert await stats_repo.list_chat_stopwords(chat_id) == {prefix}


class _FakeBot:
    def __init__(self, username: str = "RoxySparkBot") -> None:
        self._me = SimpleNamespace(id=999, username=username)

    async def get_me(self):
        return self._me


def test_scoped_bot_commands_have_no_duplicates():
    private_cmds = [c.command for c in build_private_commands()]
    group_cmds = [c.command for c in build_group_commands()]

    assert len(private_cmds) == len(set(private_cmds))
    assert len(group_cmds) == len(set(group_cmds))

    # 私聊不应出现群专属命令或重复的 /start
    assert "start" not in private_cmds
    assert "rank" not in private_cmds
    assert "wc" not in private_cmds
    assert "lottery_roster" not in private_cmds
    assert {"menu", "acg", "lottery", "fortune", "q", "id", "version", "cancel", "help"} == set(
        private_cmds
    )

    # 群组命令应以合并后的 /wc 与 /acg 置顶，不暴露仅创建者可用的 /version
    assert group_cmds[:5] == ["wc", "acg", "fortune", "q", "lottery"]
    assert "start" not in group_cmds
    assert "rank" not in group_cmds
    assert "version" not in group_cmds
    assert "lottery_roster" not in group_cmds
    assert {"menu", "wc", "acg", "fortune", "lottery", "q", "id", "help"} == set(
        group_cmds
    )


async def test_home_keyboards_have_no_duplicate_buttons():
    bot = _FakeBot()

    grp_kb = await build_group_home_keyboard(bot, -100123456)
    grp_buttons = [btn for row in grp_kb.inline_keyboard for btn in row]
    grp_callbacks = [btn.callback_data for btn in grp_buttons]
    assert len(grp_buttons) == 7
    assert len(grp_callbacks) == len(set(grp_callbacks))
    assert all(btn.url is None for btn in grp_buttons)
    assert "menu:grp_wc" in grp_callbacks
    assert "menu:grp_rank" not in grp_callbacks
    assert "menu:version" not in grp_callbacks
    assert "acg:view:anime" in grp_callbacks
    assert "menu:grp_lottery" in grp_callbacks
    assert "menu:fortune" in grp_callbacks

    # 普通用户私聊看不到更新日志按钮
    pm_kb = await build_private_home_keyboard(bot, is_owner=False)
    pm_buttons = [btn for row in pm_kb.inline_keyboard for btn in row]
    pm_keys = [btn.callback_data or btn.url for btn in pm_buttons]
    assert len(pm_buttons) == 7
    assert len(pm_keys) == len(set(pm_keys))
    assert "menu:pm_lottery" in pm_keys
    assert "acg:view:anime" in pm_keys
    assert "menu:fortune" in pm_keys
    assert "menu:version" not in pm_keys

    # 创建者私聊可见更新日志按钮
    owner_kb = await build_private_home_keyboard(bot, is_owner=True)
    owner_keys = [
        btn.callback_data or btn.url
        for row in owner_kb.inline_keyboard
        for btn in row
    ]
    assert "menu:version" in owner_keys

    # 拉群按钮保留必要管理员权限勾选，确保免受 Privacy Mode 限制
    add_btn = pm_buttons[0]
    assert add_btn.url is not None and "admin=" in add_btn.url

    hub_kb = build_private_lottery_hub_keyboard()
    hub_callbacks = [
        btn.callback_data for row in hub_kb.inline_keyboard for btn in row
    ]
    assert hub_callbacks == [
        "lotw_pick_group",
        "lotrk_pick_group",
        "lot_roster_start",
        "menu:home",
    ]


def test_rank_and_wc_keyboards_support_target_chat_id():
    grp_rank = build_rank_keyboard("today")
    assert [b.callback_data for b in grp_rank.inline_keyboard[0]] == [
        "rank:today",
        "rank:week",
        "rank:month",
        "rank:all",
    ]

    pm_rank = build_rank_keyboard("week", target_chat_id=-10099)
    assert [b.callback_data for b in pm_rank.inline_keyboard[0]] == [
        "rank:today:-10099",
        "rank:week:-10099",
        "rank:month:-10099",
        "rank:all:-10099",
    ]

    pm_wc = build_wc_keyboard("month", target_chat_id=-10099)
    assert [b.callback_data for b in pm_wc.inline_keyboard[0]] == [
        "wc:today:-10099",
        "wc:week:-10099",
        "wc:month:-10099",
        "wc:all:-10099",
    ]


def test_schedule_keyboard_and_status():
    kb = build_schedule_keyboard("interval", 6, target_chat_id=-1001)
    buttons = [btn for row in kb.inline_keyboard for btn in row]
    callbacks = [btn.callback_data for btn in buttons]
    assert len(callbacks) == len(set(callbacks))
    assert "wcs:-1001:interval:2:0" in callbacks
    assert "wcs:-1001:interval:6:0" in callbacks
    assert "wcs:-1001:interval:12:0" in callbacks
    assert "wcs:-1001:daily:12:0" in callbacks
    assert "wcs:-1001:daily:18:0" in callbacks
    assert "wcs:-1001:daily:22:0" in callbacks
    assert "wcs:-1001:weekly:22:0" in callbacks
    assert "wcs:-1001:off:22:0" in callbacks
    active_btns = [btn.text for btn in buttons if btn.text.startswith("✅ ")]
    assert active_btns == ["✅ 每 6 小时"]

    assert format_schedule_status("interval", 6) == "每 6 小时自动播报"
    assert format_schedule_status("daily", 22, 5) == "每日 22:05"
    assert format_schedule_status("weekly", 22, 0) == "每周日 22:00"
    assert format_schedule_status("off") == "已关闭"


async def test_wordcloud_report_caption_format(stats_repo: StatsRepo):
    svc = StatsService(stats_repo, Tokenizer())
    now = datetime(2026, 12, 2, 22, 5, tzinfo=ZoneInfo("Asia/Shanghai"))
    users = [
        (1, "くるみ ときさき", 5),
        (2, "Aether C", 4),
        (3, "Ria Aris", 3),
        (4, "UserFour", 2),
        (5, "UserFive", 1),
    ]
    for uid, name, count in users:
        for _ in range(count):
            await svc.record_text_message(
                chat_id=-10088,
                user_id=uid,
                display_name=name,
                username="",
                text="今天模型话题好热闹啊",
                now=now,
            )

    caption = await svc.format_wordcloud_report_caption(
        chat_id=-10088, period="today", top_n=10, now=now
    )
    assert "RoxySparkBot · 今日热词与活跃榜" in caption
    assert "12-02" in caption
    assert "统计截至 22:05" in caption
    assert "<b>5</b> 位群友" in caption
    assert "<b>15</b> 条消息" in caption
    assert "🥇 <b>くるみ ときさき</b> · 5 条 (33.3%)" in caption
    assert "5. <b>UserFive</b> · 1 条 (6.7%)" in caption
    assert "周榜每周一重算" in caption

    all_caption = await svc.format_wordcloud_report_caption(
        chat_id=-10088, period="all", top_n=10, now=now
    )
    assert "历史总榜与热词" in all_caption

    # 验证周榜每周一重算、月榜每月 1 日重算
    wed = datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))  # 周三
    assert svc.get_date_range("week", now=wed) == ("2026-11-30", "2026-12-02")  # 周一到周三
    assert svc.get_date_range("month", now=wed) == ("2026-12-01", "2026-12-02")  # 1日到2日
