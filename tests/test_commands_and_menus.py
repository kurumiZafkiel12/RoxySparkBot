from __future__ import annotations

from types import SimpleNamespace

from bot.handlers.common import build_group_home_keyboard, build_private_home_keyboard
from bot.handlers.lottery import build_private_lottery_hub_keyboard
from bot.handlers.stats import build_rank_keyboard, build_wc_keyboard
from bot.main import build_group_commands, build_private_commands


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
    assert {"menu", "lottery", "q", "cancel", "help"} == set(private_cmds)

    # 群组不应出现重复的 /start 或冗余命令
    assert "start" not in group_cmds
    assert "lottery_roster" not in group_cmds
    assert {"menu", "rank", "wc", "lottery", "q", "help"} == set(group_cmds)


async def test_home_keyboards_have_no_duplicate_buttons():
    bot = _FakeBot()

    grp_kb = await build_group_home_keyboard(bot, -100123456)
    grp_buttons = [btn for row in grp_kb.inline_keyboard for btn in row]
    grp_callbacks = [btn.callback_data for btn in grp_buttons]
    assert len(grp_buttons) == 6
    assert len(grp_callbacks) == len(set(grp_callbacks))
    assert all(btn.url is None for btn in grp_buttons)
    assert "menu:grp_lottery" in grp_callbacks

    pm_kb = await build_private_home_keyboard(bot)
    pm_buttons = [btn for row in pm_kb.inline_keyboard for btn in row]
    pm_keys = [btn.callback_data or btn.url for btn in pm_buttons]
    assert len(pm_buttons) == 5
    assert len(pm_keys) == len(set(pm_keys))
    assert "menu:pm_lottery" in pm_keys

    hub_kb = build_private_lottery_hub_keyboard()
    hub_callbacks = [
        btn.callback_data for row in hub_kb.inline_keyboard for btn in row
    ]
    assert hub_callbacks == ["lotw_pick_group", "lot_roster_start", "menu:home"]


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
    ]
