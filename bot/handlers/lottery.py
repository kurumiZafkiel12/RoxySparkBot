from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyParameters,
)

from bot.db.lottery_repo import LotteryRecord
from bot.handlers.stats import is_chat_admin
from bot.services.lottery_service import (
    ButtonRefreshThrottler,
    LotteryService,
    format_draw_time,
    parse_draw_time,
    parse_roster_input,
)
from bot.services.stats_service import PERIOD_LABELS

if TYPE_CHECKING:
    from bot.scheduler.jobs import SchedulerManager

logger = logging.getLogger(__name__)


class LotteryCreateStates(StatesGroup):
    prize_title = State()
    prize_desc = State()
    winner_count = State()
    draw_mode = State()
    draw_value = State()
    requirement_mode = State()
    requirement_value = State()
    confirm = State()


class RosterLotteryStates(StatesGroup):
    prize_title = State()
    winner_count = State()
    draw_time = State()
    roster_ids = State()
    confirm = State()


class RankLotteryStates(StatesGroup):
    period = State()
    top_n = State()
    prize_title = State()
    winner_count = State()
    draw_time = State()


def _winner_count_keyboard(prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="1 人", callback_data=f"{prefix}:1"),
                InlineKeyboardButton(text="2 人", callback_data=f"{prefix}:2"),
                InlineKeyboardButton(text="3 人", callback_data=f"{prefix}:3"),
                InlineKeyboardButton(text="5 人", callback_data=f"{prefix}:5"),
                InlineKeyboardButton(text="10 人", callback_data=f"{prefix}:10"),
            ]
        ]
    )


def _draw_time_keyboard(prefix: str, include_manual: bool = True) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="⏱ 30 分钟后", callback_data=f"{prefix}:30m"),
            InlineKeyboardButton(text="⏱ 1 小时后", callback_data=f"{prefix}:1h"),
            InlineKeyboardButton(text="⏱ 2 小时后", callback_data=f"{prefix}:2h"),
        ],
        [
            InlineKeyboardButton(text="🌙 21:00", callback_data=f"{prefix}:21:00"),
            InlineKeyboardButton(text="🌙 22:00", callback_data=f"{prefix}:22:00"),
            InlineKeyboardButton(text="🌙 23:00", callback_data=f"{prefix}:23:00"),
        ],
    ]
    if include_manual:
        rows.append(
            [InlineKeyboardButton(text="🖐 手动随时开奖", callback_data=f"{prefix}:manual")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_lottery_card_keyboard(
    lottery: LotteryRecord, participant_count: int
) -> InlineKeyboardMarkup | None:
    if lottery.status != "active":
        return None
    rows: list[list[InlineKeyboardButton]] = []
    if not lottery.roster_only:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🎉 立即参与（当前 {participant_count} 人）",
                    callback_data=f"lot_join:{lottery.id}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="⚡ 提前开奖（管理员/发起人）",
                callback_data=f"lot_draw:{lottery.id}",
            ),
            InlineKeyboardButton(
                text="❌ 取消",
                callback_data=f"lot_cancel:{lottery.id}",
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def execute_lottery_draw_and_notify(
    *,
    bot: Bot,
    lottery_service: LotteryService,
    throttler: ButtonRefreshThrottler,
    scheduler: "SchedulerManager",
    lottery_id: int,
) -> bool:
    """统一开奖执行器：公平抽签 -> 编辑原卡片 -> 群内公布 -> 静默私聊通知中奖者。"""
    result = await lottery_service.draw_lottery(lottery_id)
    if not result.executed or not result.lottery:
        return False
    throttler.cancel(lottery_id)
    scheduler.cancel_lottery_job(lottery_id)

    lottery = result.lottery
    # 1. 编辑原抽奖卡片
    if lottery.message_id:
        card_html = lottery_service.format_card_html(
            lottery, result.total_participants, winners=result.winners
        )
        try:
            await bot.edit_message_text(
                chat_id=lottery.chat_id,
                message_id=lottery.message_id,
                text=card_html,
                parse_mode="HTML",
                reply_markup=None,
            )
        except Exception as exc:
            logger.warning("编辑抽奖 #%s 原卡片失败: %s", lottery.id, exc)

    # 2. 群内公布中奖名单
    pages = lottery_service.format_announcement_pages(
        lottery, result.winners, result.total_participants
    )
    for index, page in enumerate(pages):
        try:
            await bot.send_message(
                chat_id=lottery.chat_id,
                text=page,
                parse_mode="HTML",
                reply_parameters=ReplyParameters(
                    message_id=lottery.message_id, allow_sending_without_reply=True
                ) if index == 0 and lottery.message_id else None,
            )
        except Exception as exc:
            logger.warning("群内发送抽奖 #%s 第 %s 页结果失败: %s", lottery.id, index + 1, exc)

    # 3. 尝试私聊通知中奖者（失败静默降级）
    for winner in result.winners:
        try:
            await bot.send_message(
                chat_id=winner.user_id,
                text=(
                    f"🎉 <b>恭喜你中奖啦！</b>\n"
                    f"你在群抽奖 <b>#{lottery.id}</b> 中抽中了奖品：<b>{html.escape(lottery.prize_title)}</b>\n"
                    f"请及时返回群内联系管理员领奖 ✨"
                ),
                parse_mode="HTML",
            )
            await lottery_service.repo.mark_winner_notified(lottery.id, winner.user_id)
            await asyncio.sleep(0.2)
        except Exception:
            # 用户未私聊启动过 Bot 时会失败，静默降级不报错
            pass

    return True


def build_private_lottery_hub_keyboard() -> InlineKeyboardMarkup:
    """私聊统一抽奖入口面板（覆盖全部 3 种抽奖模式 + 返回）。"""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🎰 常规群抽奖（群友点击报名）",
                    callback_data="lotw_pick_group",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏆 活跃榜抽奖（按排行前 N 名）",
                    callback_data="lotrk_pick_group",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎯 指定名单抽奖（粘贴 TG ID）",
                    callback_data="lot_roster_start",
                )
            ],
            [
                InlineKeyboardButton(text="⬅️ 返回主菜单", callback_data="menu:home"),
            ],
        ]
    )


async def render_group_lottery_panel(
    bot: Bot, lottery_service: LotteryService, chat_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    """构建群内抽奖活动面板文案与按钮，供 /lottery 与群主菜单共用。"""
    me = await bot.get_me()
    recent = await lottery_service.repo.list_recent_lotteries(chat_id, limit=5)
    active = [l for l in recent if l.status == "active"]

    lines = [
        "🎰 <b>本群抽奖活动</b>",
        f"当前进行中的抽奖：<b>{len(active)}</b> 个",
    ]
    if recent:
        lines.append("\n📋 <b>本群近期抽奖记录</b>：")
        badge_map = {"active": "🟢", "drawn": "🏁", "cancelled": "⛔"}
        for lot in recent:
            cnt = await lottery_service.repo.get_participant_count(lot.id)
            lines.append(
                f"{badge_map.get(lot.status, '•')} <b>#{lot.id}</b> {html.escape(lot.prize_title)}（{cnt} 人参与）"
            )
    rows: list[list[InlineKeyboardButton]] = []
    if me.username:
        lines.append("\n点击下方按钮前往私聊配置新抽奖，避免在群内刷屏 👇")
        rows.append(
            [
                InlineKeyboardButton(
                    text="🎰 常规群抽奖",
                    url=f"https://t.me/{me.username}?start=lottery_{chat_id}",
                ),
                InlineKeyboardButton(
                    text="🏆 活跃榜抽奖",
                    url=f"https://t.me/{me.username}?start=ranklot_{chat_id}",
                ),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text="🎯 指定名单抽奖",
                    url=f"https://t.me/{me.username}?start=roster_{chat_id}",
                )
            ]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def create_lottery_router(
    lottery_service: LotteryService,
    throttler: ButtonRefreshThrottler,
    scheduler: "SchedulerManager",
    default_timezone: str = "Asia/Shanghai",
) -> Router:
    router = Router(name="lottery")

    @router.message(Command("lottery"))
    async def cmd_lottery(message: Message, bot: Bot, state: FSMContext) -> None:
        await state.clear()
        if message.chat.type == ChatType.PRIVATE:
            await message.reply(
                "🎰 <b>抽奖中心</b>\n\n请选择要创建的抽奖类型 👇",
                parse_mode="HTML",
                reply_markup=build_private_lottery_hub_keyboard(),
            )
            return
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            await message.reply("请在群组或私聊中使用 /lottery。")
            return
        if not message.from_user or not await is_chat_admin(
            bot, message.chat.id, message.from_user.id
        ):
            await message.reply("⛔ 仅本群管理员可发起或管理群抽奖。")
            return

        text, kb = await render_group_lottery_panel(
            bot, lottery_service, message.chat.id
        )
        await message.reply(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(F.data == "menu:pm_lottery")
    async def cb_pm_lottery_hub(callback: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        if not callback.message:
            await callback.answer()
            return
        try:
            await callback.message.edit_text(
                "🎰 <b>抽奖中心</b>\n\n请选择要创建的抽奖类型 👇",
                parse_mode="HTML",
                reply_markup=build_private_lottery_hub_keyboard(),
            )
        except TelegramBadRequest:
            pass
        await callback.answer()

    async def _list_manageable_groups(bot: Bot, user_id: int) -> list[tuple[int, str]]:
        """列出：Bot 仍在群内 且 该用户是管理员 的群组。"""
        me = await bot.get_me()
        known = await lottery_service.stats_service.repo.list_known_groups(limit=30)
        result: list[tuple[int, str]] = []
        for cid, title in known:
            try:
                bot_member = await bot.get_chat_member(cid, me.id)
                if bot_member.status in {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}:
                    continue
            except Exception:
                continue
            if await is_chat_admin(bot, cid, user_id):
                result.append((cid, title))
        return result

    async def _begin_group_lottery_wizard(
        target_msg: Message,
        state: FSMContext,
        target_chat_id: int,
        target_title: str = "",
        edit: bool = False,
    ) -> None:
        await state.clear()
        await state.update_data(target_chat_id=target_chat_id, target_title=target_title)
        await state.set_state(LotteryCreateStates.prize_title)
        place = (
            f"📍 目标群组：<b>{html.escape(target_title)}</b>\n\n"
            if target_title
            else ""
        )
        text = (
            "🎰 <b>开始创建群抽奖</b>（随时发送 /cancel 可取消）\n\n"
            f"{place}"
            "第 1 步：请输入<b>奖品名称</b>（例如：<code>Telegram Premium 3个月</code>）："
        )
        if edit:
            try:
                await target_msg.edit_text(text, parse_mode="HTML")
                return
            except TelegramBadRequest:
                pass
        await target_msg.answer(text, parse_mode="HTML")

    @router.callback_query(F.data == "lotw_pick_group")
    async def cb_group_lottery_pick_group(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        await state.clear()
        groups = await _list_manageable_groups(bot, callback.from_user.id)
        me = await bot.get_me()
        rows: list[list[InlineKeyboardButton]] = []
        for cid, title in groups[:15]:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"💬 {title[:26]}",
                        callback_data=f"lotw_start:{cid}",
                    )
                ]
            )
        if not groups and me.username:
            rows.append(
                [
                    InlineKeyboardButton(
                        text="➕ 拉我进群并授予权限",
                        url=(
                            f"https://t.me/{me.username}?startgroup=roxy_init"
                            "&admin=manage_chat+delete_messages+pin_messages+invite_users"
                        ),
                    )
                ]
            )
        rows.append([InlineKeyboardButton(text="⬅️ 返回", callback_data="menu:pm_lottery")])
        if groups:
            text = "🎰 <b>创建常规群抽奖</b>\n\n请选择要发布抽奖的目标群组 👇"
        else:
            text = (
                "🎰 <b>创建常规群抽奖</b>\n\n"
                "⚠️ 暂未找到「我在群里、且你是管理员」的群组。\n"
                "先把我拉进群并在群里发一条消息（或 <code>/menu</code>）后，再回来选择即可。"
            )
        try:
            await callback.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
        except TelegramBadRequest:
            pass
        await callback.answer()

    @router.callback_query(F.data.startswith("lotw_start:"))
    async def cb_group_lottery_start(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        try:
            target_cid = int(callback.data.split(":", 1)[1])
        except ValueError:
            await callback.answer("无效的群组参数")
            return
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 你已不是该群管理员，或我已不在该群", show_alert=True)
            return
        title = f"群组 {target_cid}"
        try:
            chat_obj = await bot.get_chat(target_cid)
            title = chat_obj.title or title
        except Exception:
            pass
        await callback.answer(f"已选：{title}")
        await _begin_group_lottery_wizard(
            callback.message, state, target_chat_id=target_cid, target_title=title, edit=True
        )

    async def _begin_rank_lottery_wizard(
        target_msg: Message,
        state: FSMContext,
        target_chat_id: int,
        target_title: str = "",
        edit: bool = False,
    ) -> None:
        await state.clear()
        await state.update_data(target_chat_id=target_chat_id, target_title=target_title)
        await state.set_state(RankLotteryStates.period)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📅 今日活跃榜", callback_data="lotrk_period:today")],
                [
                    InlineKeyboardButton(
                        text="📆 本周活跃榜（周一重算）",
                        callback_data="lotrk_period:week",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🗓 本月活跃榜（1日重算）",
                        callback_data="lotrk_period:month",
                    )
                ],
                [InlineKeyboardButton(text="⬅️ 返回", callback_data="menu:pm_lottery")],
            ]
        )
        text = (
            "🏆 <b>创建活跃榜抽奖</b>（随时发送 /cancel 可取消）\n\n"
            f"📍 目标群组：<b>{html.escape(target_title or str(target_chat_id))}</b>\n\n"
            "第 1 步：请选择用于抽取名单的<b>活跃排行榜周期</b> 👇"
        )
        if edit:
            try:
                await target_msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
                return
            except TelegramBadRequest:
                pass
        await target_msg.answer(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(F.data == "lotrk_pick_group")
    async def cb_rank_lottery_pick_group(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        await state.clear()
        groups = await _list_manageable_groups(bot, callback.from_user.id)
        me = await bot.get_me()
        rows: list[list[InlineKeyboardButton]] = []
        for cid, title in groups[:15]:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"💬 {title[:26]}",
                        callback_data=f"lotrk_start:{cid}",
                    )
                ]
            )
        if not groups and me.username:
            rows.append(
                [
                    InlineKeyboardButton(
                        text="➕ 拉我进群并授予权限",
                        url=(
                            f"https://t.me/{me.username}?startgroup=roxy_init"
                            "&admin=manage_chat+delete_messages+pin_messages+invite_users"
                        ),
                    )
                ]
            )
        rows.append([InlineKeyboardButton(text="⬅️ 返回", callback_data="menu:pm_lottery")])
        if groups:
            text = "🏆 <b>创建活跃榜抽奖</b>\n\n请选择要读取活跃榜并发布抽奖的群组 👇"
        else:
            text = (
                "🏆 <b>创建活跃榜抽奖</b>\n\n"
                "⚠️ 暂未找到已登记的可用群组。\n"
                "先把我拉进群并在群里发 <code>/menu</code> 登记后，再回来选择即可。"
            )
        try:
            await callback.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
        except TelegramBadRequest:
            pass
        await callback.answer()

    @router.callback_query(F.data.startswith("lotrk_start:"))
    async def cb_rank_lottery_start(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        try:
            target_cid = int(callback.data.split(":", 1)[1])
        except ValueError:
            await callback.answer("无效的群组参数")
            return
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 仅该群管理员可发起群抽奖活动", show_alert=True)
            return
        title = f"群组 {target_cid}"
        try:
            chat_obj = await bot.get_chat(target_cid)
            title = chat_obj.title or title
        except Exception:
            pass
        await callback.answer(f"已选：{title}")
        await _begin_rank_lottery_wizard(
            callback.message, state, target_chat_id=target_cid, target_title=title, edit=True
        )

    @router.callback_query(RankLotteryStates.period, F.data.startswith("lotrk_period:"))
    async def cb_rank_lottery_period(callback: CallbackQuery, state: FSMContext) -> None:
        period = (callback.data or "").split(":", 1)[1]
        if period not in {"today", "week", "month"}:
            await callback.answer("无效周期")
            return
        await state.update_data(rank_period=period)
        await state.set_state(RankLotteryStates.top_n)
        label = PERIOD_LABELS[period]
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="前 5 名", callback_data="lotrk_topn:5"),
                    InlineKeyboardButton(text="前 10 名", callback_data="lotrk_topn:10"),
                    InlineKeyboardButton(text="前 20 名", callback_data="lotrk_topn:20"),
                    InlineKeyboardButton(text="前 30 名", callback_data="lotrk_topn:30"),
                ],
                [InlineKeyboardButton(text="⬅️ 重选周期", callback_data="lotrk_back_period")],
            ]
        )
        await callback.answer(f"已选：{label}")
        if callback.message:
            try:
                await callback.message.edit_text(
                    f"🏆 <b>创建活跃榜抽奖</b>\n\n"
                    f"已选榜单：<b>{label}活跃榜</b>\n"
                    "第 2 步：请选择取排行榜<b>前多少名</b>作为抽奖名单（点下方按钮，或直接回复 2~100 的整数）：",
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            except TelegramBadRequest:
                pass

    @router.callback_query(RankLotteryStates.top_n, F.data == "lotrk_back_period")
    async def cb_rank_lottery_back_period(callback: CallbackQuery, state: FSMContext) -> None:
        data = await state.get_data()
        await callback.answer()
        if callback.message and data.get("target_chat_id"):
            await _begin_rank_lottery_wizard(
                callback.message,
                state,
                target_chat_id=int(data["target_chat_id"]),
                target_title=str(data.get("target_title") or ""),
                edit=True,
            )

    async def _load_rank_roster_and_ask_prize(
        msg: Message, state: FSMContext, top_n: int, edit: bool = False
    ) -> None:
        data = await state.get_data()
        target_cid = int(data["target_chat_id"])
        period = str(data.get("rank_period") or "week")
        label = PERIOD_LABELS.get(period, "本周")
        rank_entries, _ = await lottery_service.stats_service.get_ranking(
            chat_id=target_cid, period=period, limit=top_n
        )
        if len(rank_entries) < 2:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="⬅️ 换一个榜单周期", callback_data="lotrk_back_period")]
                ]
            )
            warn_text = (
                f"⚠️ 该群<b>{label}活跃榜</b>目前仅有 <b>{len(rank_entries)}</b> 位发言成员，"
                "至少需要 2 人才能发起抽奖。\n请切换为「本周」或「本月」活跃榜再试。"
            )
            if edit:
                try:
                    await msg.edit_text(warn_text, parse_mode="HTML", reply_markup=kb)
                    return
                except TelegramBadRequest:
                    pass
            await msg.answer(warn_text, parse_mode="HTML", reply_markup=kb)
            return

        roster_entries = [(e.user_id, e.display_name) for e in rank_entries]
        prize_desc = f"活跃榜抽奖（{label}前 {top_n} 名，实际入围 {len(roster_entries)} 人）"
        await state.update_data(
            rank_top_n=top_n,
            roster_entries=roster_entries,
            roster_invalid=[],
            prize_desc=prize_desc,
        )
        await state.set_state(RankLotteryStates.prize_title)
        text = (
            f"🏆 <b>已拉取{label}活跃榜名单</b>（目标前 {top_n} 名，实际入围 <b>{len(roster_entries)}</b> 人）\n\n"
            "第 3 步：请输入<b>奖品名称</b>（例如：<code>活跃群友限定福利</code>）："
        )
        if edit:
            try:
                await msg.edit_text(text, parse_mode="HTML")
                return
            except TelegramBadRequest:
                pass
        await msg.answer(text, parse_mode="HTML")

    @router.callback_query(RankLotteryStates.top_n, F.data.startswith("lotrk_topn:"))
    async def cb_rank_lottery_topn(callback: CallbackQuery, state: FSMContext) -> None:
        top_n = int((callback.data or "lotrk_topn:10").split(":", 1)[1])
        await callback.answer(f"已选前 {top_n} 名")
        if callback.message:
            await _load_rank_roster_and_ask_prize(
                callback.message, state, top_n=top_n, edit=True
            )

    @router.message(RankLotteryStates.top_n, F.text, ~F.text.startswith("/"))
    async def msg_rank_lottery_topn(message: Message, state: FSMContext) -> None:
        try:
            top_n = int((message.text or "").strip())
            if not (2 <= top_n <= 100):
                raise ValueError
        except ValueError:
            await message.reply("请输入 2~100 之间的整数，或点击上方快捷按钮。")
            return
        await _load_rank_roster_and_ask_prize(message, state, top_n=top_n, edit=False)

    @router.message(RankLotteryStates.prize_title, F.text, ~F.text.startswith("/"))
    async def msg_rank_lottery_prize_title(message: Message, state: FSMContext) -> None:
        title = (message.text or "").strip()
        if not title or len(title) > 100:
            await message.reply("请输入 1~100 字以内的奖品名称。")
            return
        data = await state.get_data()
        total = len(data.get("roster_entries") or [])
        await state.update_data(prize_title=title)
        await state.set_state(RankLotteryStates.winner_count)
        await message.reply(
            f"第 4 步：请选择<b>中奖人数</b>（当前入围 <b>{total}</b> 人，中奖人数需小于 {total}）：",
            parse_mode="HTML",
            reply_markup=_winner_count_keyboard("lotrk_wc"),
        )

    async def _ask_rank_draw_time(msg: Message, state: FSMContext, edit: bool = False) -> None:
        await state.set_state(RankLotteryStates.draw_time)
        text = (
            f"第 5 步：请选择<b>开奖时间</b>（时区 <code>{default_timezone}</code>）：\n"
            "直接点下方快捷按钮，或手动输入如 <code>22:30</code> / <code>2026-12-03 21:00</code>"
        )
        kb = _draw_time_keyboard("lotrk_time", include_manual=True)
        if edit:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.reply(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(RankLotteryStates.winner_count, F.data.startswith("lotrk_wc:"))
    async def cb_rank_lottery_winner_count(callback: CallbackQuery, state: FSMContext) -> None:
        count = int((callback.data or "lotrk_wc:1").split(":", 1)[1])
        data = await state.get_data()
        total = len(data.get("roster_entries") or [])
        if count >= total:
            await callback.answer(
                f"入围仅 {total} 人，中奖人数必须小于 {total}", show_alert=True
            )
            return
        await state.update_data(winner_count=count)
        await callback.answer(f"已选 {count} 人")
        if callback.message:
            await _ask_rank_draw_time(callback.message, state, edit=True)

    @router.message(RankLotteryStates.winner_count, F.text, ~F.text.startswith("/"))
    async def msg_rank_lottery_winner_count(message: Message, state: FSMContext) -> None:
        data = await state.get_data()
        total = len(data.get("roster_entries") or [])
        try:
            count = int((message.text or "").strip())
            if not (1 <= count < total):
                raise ValueError
        except ValueError:
            await message.reply(f"请输入 1~{max(1, total - 1)} 之间的整数（需小于入围人数 {total}）。")
            return
        await state.update_data(winner_count=count)
        await _ask_rank_draw_time(message, state, edit=False)

    @router.callback_query(RankLotteryStates.draw_time, F.data.startswith("lotrk_time:"))
    async def cb_rank_lottery_draw_time(callback: CallbackQuery, state: FSMContext) -> None:
        val = (callback.data or "").split(":", 1)[1]
        if val == "manual":
            await state.update_data(draw_mode="manual", draw_at=None)
            await callback.answer("已选：手动开奖")
        else:
            dt = parse_draw_time(val, tz_name=default_timezone)
            if not dt:
                await callback.answer("时间无效，请重选", show_alert=True)
                return
            await state.update_data(draw_mode="time", draw_at=dt.isoformat())
            await callback.answer(f"已选：{dt.strftime('%m-%d %H:%M')}")
        if callback.message:
            await _show_roster_confirm(callback.message, state, edit=True)

    @router.message(RankLotteryStates.draw_time, F.text, ~F.text.startswith("/"))
    async def msg_rank_lottery_draw_time(message: Message, state: FSMContext) -> None:
        raw = (message.text or "").strip()
        if raw.lower() in {"手动", "manual"}:
            await state.update_data(draw_mode="manual", draw_at=None)
        else:
            dt = parse_draw_time(raw, tz_name=default_timezone)
            if not dt:
                await message.reply(
                    "时间格式无效或早于当前时间，请重新输入（例如 <code>22:00</code>、<code>2h</code> 或点上方按钮）。",
                    parse_mode="HTML",
                )
                return
            await state.update_data(draw_mode="time", draw_at=dt.isoformat())
        await _show_roster_confirm(message, state, edit=False)

    async def _show_roster_target_picker(
        msg: Message, bot: Bot, user_id: int, edit: bool = False
    ) -> None:
        groups = await _list_manageable_groups(bot, user_id)
        me = await bot.get_me()
        rows: list[list[InlineKeyboardButton]] = []
        for cid, title in groups[:15]:
            rows.append(
                [InlineKeyboardButton(text=f"💬 发到群：{title[:24]}", callback_data=f"lotr_tgt:{cid}")]
            )
        rows.append(
            [InlineKeyboardButton(text="📩 不发群，仅私聊给我（私人抽奖）", callback_data="lotr_tgt:self")]
        )
        # 仅在没有可管理群组时展示拉群引导，避免与主菜单重复
        if not groups and me.username:
            rows.append(
                [
                    InlineKeyboardButton(
                        text="➕ 拉我进群并授予权限",
                        url=(
                            f"https://t.me/{me.username}?startgroup=roxy_init"
                            "&admin=manage_chat+delete_messages+pin_messages+invite_users"
                        ),
                    )
                ]
            )
        rows.append([InlineKeyboardButton(text="⬅️ 返回", callback_data="menu:pm_lottery")])
        if groups:
            text = (
                "🎯 <b>创建指定名单定时抽奖</b>\n\n"
                "第 0 步：请选择<b>抽奖卡片和开奖结果发布到哪里</b> 👇"
            )
        else:
            text = (
                "🎯 <b>创建指定名单定时抽奖</b>\n\n"
                "⚠️ 目前没找到「我在群里、且你是管理员」的群组，所以还不能发群抽奖。\n\n"
                "你可以：\n"
                "1️⃣ 点「先把我拉进群并设为管理员」，拉完在群里发 <code>/menu</code> 让我登记，再回来重新点；\n"
                "2️⃣ 或选「私人抽奖」：抽奖卡片和开奖结果只发到这里，由你自己通知中奖者。"
            )
        kb = InlineKeyboardMarkup(inline_keyboard=rows)
        if edit:
            try:
                await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
                return
            except TelegramBadRequest:
                pass
        await msg.answer(text, parse_mode="HTML", reply_markup=kb)

    async def _begin_roster_wizard(
        target_msg: Message,
        state: FSMContext,
        target_chat_id: int,
        target_title: str = "",
        edit: bool = False,
    ) -> None:
        await state.clear()
        await state.update_data(target_chat_id=target_chat_id, target_title=target_title)
        await state.set_state(RosterLotteryStates.prize_title)
        place = (
            f"📍 发布位置：<b>{html.escape(target_title)}</b>\n\n"
            if target_chat_id < 0
            else "📍 发布位置：<b>私人抽奖（仅发到这个私聊）</b>\n\n"
        )
        text = (
            "🎯 <b>创建指定名单定时抽奖</b>（随时发 /cancel 取消）\n\n"
            f"{place}"
            "第 1 步：请输入<b>奖品名称</b>（例如：<code>神秘大奖</code>）："
        )
        if edit:
            try:
                await target_msg.edit_text(text, parse_mode="HTML")
                return
            except TelegramBadRequest:
                pass
        await target_msg.answer(text, parse_mode="HTML")

    @router.message(Command("lottery_roster"))
    async def cmd_lottery_roster(
        message: Message, bot: Bot, state: FSMContext
    ) -> None:
        if message.chat.type == ChatType.PRIVATE:
            await state.clear()
            if message.from_user:
                await _show_roster_target_picker(message, bot, message.from_user.id)
            return
        if not message.from_user or not await is_chat_admin(
            bot, message.chat.id, message.from_user.id
        ):
            await message.reply("⛔ 群内仅管理员可发起指定名单抽奖。")
            return
        me = await bot.get_me()
        roster_link = f"https://t.me/{me.username}?start=roster_{message.chat.id}"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🎯 前往私聊输入名单并定时开奖", url=roster_link)]
            ]
        )
        await message.reply(
            "点击下方按钮前往私聊粘贴 TG 用户 ID 名单并设置开奖时间，开奖结果会自动发到本群 👇",
            reply_markup=kb,
        )

    @router.callback_query(F.data == "lot_roster_start")
    async def cb_roster_start(callback: CallbackQuery, bot: Bot, state: FSMContext) -> None:
        await callback.answer()
        if not callback.message or not callback.from_user:
            return
        if callback.message.chat.type != ChatType.PRIVATE:
            await callback.message.answer("请在私聊中创建指定名单抽奖。")
            return
        await state.clear()
        await _show_roster_target_picker(
            callback.message, bot, callback.from_user.id, edit=True
        )

    @router.callback_query(F.data.startswith("lotr_tgt:"))
    async def cb_roster_pick_target(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        raw = callback.data.split(":", 1)[1]
        if raw == "self":
            await callback.answer("已选：私人抽奖")
            await _begin_roster_wizard(
                callback.message, state, target_chat_id=callback.message.chat.id, edit=True
            )
            return
        target_cid = int(raw)
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 你已不是该群管理员，或我已不在该群", show_alert=True)
            return
        title = f"群组 {target_cid}"
        try:
            chat_obj = await bot.get_chat(target_cid)
            title = chat_obj.title or title
        except Exception:
            pass
        await callback.answer(f"已选：{title}")
        await _begin_roster_wizard(
            callback.message, state, target_chat_id=target_cid, target_title=title, edit=True
        )

    @router.message(CommandStart(deep_link=True))
    async def cmd_start_lottery_wizard(
        message: Message, bot: Bot, state: FSMContext
    ) -> None:
        if message.chat.type != ChatType.PRIVATE or not message.text:
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            return
        payload = parts[1]
        if payload.startswith("ranklot_"):
            raw_chat_id = payload.removeprefix("ranklot_")
            try:
                target_chat_id = int(raw_chat_id)
            except ValueError:
                await message.reply("无效的群组参数。")
                return
            if not message.from_user or not await is_chat_admin(
                bot, target_chat_id, message.from_user.id
            ):
                await message.reply("⛔ 仅该群管理员可发起群内活跃榜抽奖。")
                return
            title = f"群组 {target_chat_id}"
            try:
                chat_obj = await bot.get_chat(target_chat_id)
                title = chat_obj.title or title
            except Exception:
                pass
            await _begin_rank_lottery_wizard(
                message, state, target_chat_id=target_chat_id, target_title=title
            )
            return

        if payload.startswith("roster_"):
            raw_chat_id = payload.removeprefix("roster_")
            try:
                target_chat_id = int(raw_chat_id)
            except ValueError:
                await message.reply("无效的群组参数。")
                return
            if not message.from_user or not await is_chat_admin(
                bot, target_chat_id, message.from_user.id
            ):
                await message.reply("⛔ 你不是该群的管理员，无法创建群内指定名单抽奖。")
                return
            title = f"群组 {target_chat_id}"
            try:
                chat_obj = await bot.get_chat(target_chat_id)
                title = chat_obj.title or title
            except Exception:
                pass
            await _begin_roster_wizard(
                message, state, target_chat_id=target_chat_id, target_title=title
            )
            return

        if not payload.startswith("lottery_"):
            return
        raw_chat_id = payload.removeprefix("lottery_")
        try:
            target_chat_id = int(raw_chat_id)
        except ValueError:
            await message.reply("无效的群组参数。")
            return

        if not message.from_user or not await is_chat_admin(
            bot, target_chat_id, message.from_user.id
        ):
            await message.reply("⛔ 你不是该群的管理员，无法创建抽奖。")
            return

        title = f"群组 {target_chat_id}"
        try:
            chat_obj = await bot.get_chat(target_chat_id)
            title = chat_obj.title or title
        except Exception:
            pass
        await _begin_group_lottery_wizard(
            message, state, target_chat_id=target_chat_id, target_title=title
        )

    @router.message(RosterLotteryStates.prize_title, F.text, ~F.text.startswith("/"))
    async def roster_prize_title(message: Message, state: FSMContext) -> None:
        title = (message.text or "").strip()
        if not title or len(title) > 100:
            await message.reply("请输入 1~100 字以内的奖品名称。")
            return
        await state.update_data(prize_title=title)
        await state.set_state(RosterLotteryStates.winner_count)
        await message.reply(
            "第 2 步：请选择<b>中奖人数</b>（点下方按钮，或直接回复数字）：",
            parse_mode="HTML",
            reply_markup=_winner_count_keyboard("lotr_wc"),
        )

    async def _ask_roster_draw_time(msg: Message, state: FSMContext, edit: bool = False) -> None:
        await state.set_state(RosterLotteryStates.draw_time)
        text = (
            f"第 3 步：请选择<b>开奖时间</b>（时区 <code>{default_timezone}</code>）：\n"
            "直接点下方快捷按钮，或手动输入如 <code>22:30</code> / <code>2026-12-01 21:00</code>"
        )
        kb = _draw_time_keyboard("lotr_time", include_manual=True)
        if edit:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.reply(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(RosterLotteryStates.winner_count, F.data.startswith("lotr_wc:"))
    async def roster_winner_count_btn(callback: CallbackQuery, state: FSMContext) -> None:
        count = int((callback.data or "lotr_wc:1").split(":", 1)[1])
        await state.update_data(winner_count=count)
        await callback.answer(f"已选 {count} 人")
        if callback.message:
            await _ask_roster_draw_time(callback.message, state, edit=True)

    @router.message(RosterLotteryStates.winner_count, F.text, ~F.text.startswith("/"))
    async def roster_winner_count(message: Message, state: FSMContext) -> None:
        try:
            count = int((message.text or "").strip())
            if not (1 <= count <= 50):
                raise ValueError
        except ValueError:
            await message.reply("请输入 1~50 之间的整数，或点击上方按钮。")
            return
        await state.update_data(winner_count=count)
        await _ask_roster_draw_time(message, state, edit=False)

    async def _ask_roster_ids(msg: Message, state: FSMContext, edit: bool = False) -> None:
        await state.set_state(RosterLotteryStates.roster_ids)
        text = (
            "第 4 步：请直接发送<b>参与抽奖的 TG 用户 ID 名单</b>：\n"
            "• 支持换行、空格或逗号分隔多个纯数字 ID\n"
            "• 也支持每行写成 <code>用户ID 昵称</code>（方便开奖展示）\n\n"
            "格式示例（⚠️ 请换成真实 ID，示例 ID 会被拒绝）：\n<code>123456789\n234567890 小明\n345678901</code>"
        )
        if edit:
            await msg.edit_text(text, parse_mode="HTML")
        else:
            await msg.reply(text, parse_mode="HTML")

    @router.callback_query(RosterLotteryStates.draw_time, F.data.startswith("lotr_time:"))
    async def roster_draw_time_btn(callback: CallbackQuery, state: FSMContext) -> None:
        val = (callback.data or "").split(":", 1)[1]
        if val == "manual":
            await state.update_data(draw_mode="manual", draw_at=None)
            await callback.answer("已选：手动开奖")
        else:
            dt = parse_draw_time(val, tz_name=default_timezone)
            if not dt:
                await callback.answer("时间无效，请重选", show_alert=True)
                return
            await state.update_data(draw_mode="time", draw_at=dt.isoformat())
            await callback.answer(f"已选：{dt.strftime('%m-%d %H:%M')}")
        if callback.message:
            await _ask_roster_ids(callback.message, state, edit=True)

    @router.message(RosterLotteryStates.draw_time, F.text, ~F.text.startswith("/"))
    async def roster_draw_time(message: Message, state: FSMContext) -> None:
        raw = (message.text or "").strip()
        if raw.lower() in {"手动", "manual"}:
            await state.update_data(draw_mode="manual", draw_at=None)
        else:
            dt = parse_draw_time(raw, tz_name=default_timezone)
            if not dt:
                await message.reply(
                    "时间格式无效或早于当前时间，请重新输入（例如 <code>22:00</code>、<code>2h</code> 或点上方按钮）。",
                    parse_mode="HTML",
                )
                return
            await state.update_data(draw_mode="time", draw_at=dt.isoformat())

        await _ask_roster_ids(message, state, edit=False)

    async def _show_roster_confirm(
        msg: Message, state: FSMContext, edit: bool = False
    ) -> None:
        data = await state.get_data()
        entries: list[tuple[int, str]] = [
            (int(uid), str(name)) for uid, name in data["roster_entries"]
        ]
        await state.set_state(RosterLotteryStates.confirm)
        draw_desc = (
            f"定时开奖（{format_draw_time(data['draw_at'], default_timezone)}）"
            if data.get("draw_mode") == "time" and data.get("draw_at")
            else "手动开奖（由你随时点按钮开奖）"
        )
        target_cid = int(data["target_chat_id"])
        place = (
            f"群组「{data.get('target_title') or target_cid}」"
            if target_cid < 0
            else "私人抽奖（仅发到这个私聊）"
        )
        preview_names = "\n".join(
            f"  {i}. {html.escape(name)} (<code>{uid}</code>)"
            for i, (uid, name) in enumerate(entries[:20], start=1)
        )
        if len(entries) > 20:
            preview_names += f"\n  … 其余 {len(entries) - 20} 人"
        invalid = data.get("roster_invalid") or []
        warn_line = (
            f"\n\n⚠️ 已忽略 {len(invalid)} 条无效输入：{html.escape('、'.join(invalid[:5]))}"
            if invalid
            else ""
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="🚀 确认创建", callback_data="lotr_pub:yes"),
                    InlineKeyboardButton(text="❌ 取消", callback_data="lotr_pub:no"),
                ]
            ]
        )
        source_desc = str(data.get("prize_desc") or "指定 TG 用户 ID 名单抽奖")
        text = (
            f"📋 <b>请确认名单抽奖配置</b>\n\n"
            f"📍 发布位置：{html.escape(place)}\n"
            f"🏷 来源：{html.escape(source_desc)}\n"
            f"🎁 奖品：{html.escape(data['prize_title'])}\n"
            f"🏆 中奖人数：{data['winner_count']} 人（共 {len(entries)} 人参与）\n"
            f"⏱ 开奖方式：{html.escape(draw_desc)}\n"
            f"👥 参与名单：\n{preview_names}"
            f"{warn_line}"
        )
        if edit:
            try:
                await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
                return
            except TelegramBadRequest:
                pass
        await msg.answer(text, parse_mode="HTML", reply_markup=kb)

    @router.message(RosterLotteryStates.roster_ids, F.text, ~F.text.startswith("/"))
    async def roster_ids_input(message: Message, state: FSMContext) -> None:
        raw = (message.text or "").strip()
        entries, invalid = parse_roster_input(raw)
        if not entries:
            sample_hit = any("示例" in x for x in invalid)
            await message.reply(
                "⚠️ 你发送的是说明里的<b>示例 ID</b>，请换成真实参与者的 TG 用户 ID。"
                if sample_hit
                else "未识别到任何合法的 TG 用户 ID（需为 5~12 位纯数字），请重新发送。",
                parse_mode="HTML",
            )
            return
        await state.update_data(roster_entries=entries, roster_invalid=invalid)

        data = await state.get_data()
        winner_count = int(data["winner_count"])
        if len(entries) <= winner_count:
            # 名单人数 <= 中奖人数：抽奖无意义，必须让用户修正
            rows = []
            if len(entries) > 1:
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"把中奖人数改为 {len(entries) - 1} 人",
                            callback_data=f"lotr_fixwc:{len(entries) - 1}",
                        )
                    ]
                )
            await message.reply(
                f"⚠️ 名单只有 <b>{len(entries)}</b> 人，但中奖人数是 <b>{winner_count}</b> 人——"
                f"这样人人都中奖，抽奖就没有意义了。\n\n"
                f"请<b>重新发送更完整的名单</b>（直接发即可），"
                + ("或点下方按钮调小中奖人数。" if rows else "至少需要 2 人才能抽奖。"),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
            )
            return

        await _show_roster_confirm(message, state)

    @router.callback_query(RosterLotteryStates.roster_ids, F.data.startswith("lotr_fixwc:"))
    async def roster_fix_winner_count(callback: CallbackQuery, state: FSMContext) -> None:
        count = int((callback.data or "lotr_fixwc:1").split(":", 1)[1])
        data = await state.get_data()
        if not data.get("roster_entries") or count < 1 or count >= len(data["roster_entries"]):
            await callback.answer("请重新发送名单", show_alert=True)
            return
        await state.update_data(winner_count=count)
        await callback.answer(f"中奖人数已改为 {count} 人")
        if callback.message:
            await _show_roster_confirm(callback.message, state, edit=True)

    @router.callback_query(RosterLotteryStates.confirm, F.data.startswith("lotr_pub:"))
    async def roster_publish(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        action = (callback.data or "").split(":", 1)[1]
        data = await state.get_data()
        await state.clear()
        if action != "yes" or not callback.from_user:
            await callback.answer("已取消")
            await callback.message.edit_text("已取消创建指定名单抽奖。")
            return

        entries: list[tuple[int, str]] = [
            (int(uid), str(name)) for uid, name in data["roster_entries"]
        ]
        target_chat_id = int(data["target_chat_id"])
        winner_count = int(data["winner_count"])
        if len(entries) <= winner_count:
            await callback.answer("名单人数不足，请重新创建", show_alert=True)
            return
        # 发群前再校验一次权限（防止向导期间被撤销管理员 / Bot 被踢）
        if target_chat_id < 0 and not await is_chat_admin(
            bot, target_chat_id, callback.from_user.id
        ):
            await callback.answer("⛔ 你已不是该群管理员，或我已不在该群", show_alert=True)
            await callback.message.edit_text("创建失败：目标群权限已变化，请重新创建。")
            return
        # 定时开奖时间可能在向导停留期间已过期
        if data.get("draw_mode") == "time" and data.get("draw_at"):
            if datetime.fromisoformat(data["draw_at"]) <= datetime.now(
                datetime.fromisoformat(data["draw_at"]).tzinfo
            ):
                await callback.answer("开奖时间已过，请重新创建", show_alert=True)
                await callback.message.edit_text("创建失败：你选的开奖时间已经过了，请重新创建。")
                return

        lottery = await lottery_service.repo.create_lottery(
            chat_id=target_chat_id,
            creator_id=callback.from_user.id,
            prize_title=data["prize_title"],
            prize_desc=str(data.get("prize_desc") or "指定 TG 用户 ID 名单抽奖"),
            winner_count=winner_count,
            draw_mode=data["draw_mode"],
            draw_at=data.get("draw_at"),
            req_in_chat=False,
            roster_only=True,
        )
        total = await lottery_service.repo.add_participants_bulk(lottery.id, entries)
        card_html = lottery_service.format_card_html(lottery, participant_count=total)
        try:
            sent = await bot.send_message(
                chat_id=target_chat_id,
                text=card_html,
                parse_mode="HTML",
                reply_markup=build_lottery_card_keyboard(lottery, total),
            )
        except Exception as exc:
            await lottery_service.cancel_lottery(lottery.id)
            await callback.answer("发送失败", show_alert=True)
            await callback.message.edit_text(
                f"创建失败：无法向目标位置发送抽奖卡片（{html.escape(str(exc))[:120]}），已自动撤销。",
                parse_mode="HTML",
            )
            return
        await lottery_service.repo.set_message_id(lottery.id, sent.message_id)
        if lottery.draw_mode == "time":
            scheduler.schedule_lottery_draw(lottery)

        await callback.answer("创建成功！")
        if target_chat_id < 0:
            where = f"已发布到群「{html.escape(data.get('target_title') or str(target_chat_id))}」"
        else:
            where = "抽奖卡片已发在上方，开奖结果也会发到这里"
        when = (
            f"将于 {format_draw_time(data['draw_at'], default_timezone)} 自动开奖"
            if lottery.draw_mode == "time"
            else "请在你想开奖时点卡片上的「提前开奖」"
        )
        await callback.message.edit_text(
            f"✅ 指定名单抽奖 <b>#{lottery.id}</b> 创建成功（{total} 人参与，抽 {winner_count} 人）\n"
            f"📍 {where}\n⏱ {when}",
            parse_mode="HTML",
        )

    @router.message(LotteryCreateStates.prize_title, F.text, ~F.text.startswith("/"))
    async def wizard_prize_title(message: Message, state: FSMContext) -> None:
        title = (message.text or "").strip()
        if not title or len(title) > 100:
            await message.reply("请输入 1~100 字以内的奖品名称。")
            return
        await state.update_data(prize_title=title)
        await state.set_state(LotteryCreateStates.prize_desc)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⏭ 跳过奖品说明", callback_data="lotw_skip_desc")]
            ]
        )
        await message.reply(
            "第 2 步：请输入<b>奖品说明</b>（或直接点下方跳过按钮）：",
            parse_mode="HTML",
            reply_markup=kb,
        )

    async def _ask_wizard_winner_count(
        msg: Message, state: FSMContext, edit: bool = False
    ) -> None:
        await state.set_state(LotteryCreateStates.winner_count)
        text = "第 3 步：请选择<b>中奖人数</b>（点下方按钮，或直接回复数字）："
        kb = _winner_count_keyboard("lotw_wc")
        if edit:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.reply(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(LotteryCreateStates.prize_desc, F.data == "lotw_skip_desc")
    async def wizard_skip_desc(callback: CallbackQuery, state: FSMContext) -> None:
        await state.update_data(prize_desc="")
        await callback.answer("已跳过说明")
        if callback.message:
            await _ask_wizard_winner_count(callback.message, state, edit=True)

    @router.message(LotteryCreateStates.prize_desc, F.text, ~F.text.startswith("/"))
    async def wizard_prize_desc(message: Message, state: FSMContext) -> None:
        desc = (message.text or "").strip()
        if desc in {"无", "-", "skip", "跳过"}:
            desc = ""
        await state.update_data(prize_desc=desc[:300])
        await _ask_wizard_winner_count(message, state, edit=False)

    async def _ask_wizard_draw_mode(
        msg: Message, state: FSMContext, edit: bool = False
    ) -> None:
        await state.set_state(LotteryCreateStates.draw_mode)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⏱ 按时间定时开奖", callback_data="lotw_mode:time")],
                [InlineKeyboardButton(text="👥 满 N 人自动开奖", callback_data="lotw_mode:count")],
                [InlineKeyboardButton(text="🖐 管理员手动开奖", callback_data="lotw_mode:manual")],
            ]
        )
        text = "第 4 步：请选择<b>开奖方式</b>："
        if edit:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.reply(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(LotteryCreateStates.winner_count, F.data.startswith("lotw_wc:"))
    async def wizard_winner_count_btn(callback: CallbackQuery, state: FSMContext) -> None:
        count = int((callback.data or "lotw_wc:1").split(":", 1)[1])
        await state.update_data(winner_count=count)
        await callback.answer(f"已选 {count} 人")
        if callback.message:
            await _ask_wizard_draw_mode(callback.message, state, edit=True)

    @router.message(LotteryCreateStates.winner_count, F.text, ~F.text.startswith("/"))
    async def wizard_winner_count(message: Message, state: FSMContext) -> None:
        try:
            count = int((message.text or "").strip())
            if not (1 <= count <= 50):
                raise ValueError
        except ValueError:
            await message.reply("请输入 1~50 之间的整数，或点击上方按钮。")
            return
        await state.update_data(winner_count=count)
        await _ask_wizard_draw_mode(message, state, edit=False)

    @router.callback_query(LotteryCreateStates.draw_mode, F.data.startswith("lotw_mode:"))
    async def wizard_draw_mode(callback: CallbackQuery, state: FSMContext) -> None:
        mode = (callback.data or "").split(":", 1)[1]
        await state.update_data(draw_mode=mode, draw_at=None, target_count=None)
        await callback.answer()
        if mode == "time":
            await state.set_state(LotteryCreateStates.draw_value)
            await callback.message.edit_text(
                f"请选择开奖时间（时区 <code>{default_timezone}</code>），或直接回复如 <code>22:30</code>：",
                parse_mode="HTML",
                reply_markup=_draw_time_keyboard("lotw_time", include_manual=False),
            )
        elif mode == "count":
            await state.set_state(LotteryCreateStates.draw_value)
            await callback.message.edit_text("请输入满多少人自动开奖（正整数，如 <code>20</code>）：", parse_mode="HTML")
        else:
            await _ask_requirement_mode(callback.message, state, edit=True)

    @router.callback_query(LotteryCreateStates.draw_value, F.data.startswith("lotw_time:"))
    async def wizard_draw_time_btn(callback: CallbackQuery, state: FSMContext) -> None:
        val = (callback.data or "").split(":", 1)[1]
        dt = parse_draw_time(val, tz_name=default_timezone)
        if not dt:
            await callback.answer("时间无效", show_alert=True)
            return
        await state.update_data(draw_at=dt.isoformat())
        await callback.answer(f"已选：{dt.strftime('%m-%d %H:%M')}")
        if callback.message:
            await _ask_requirement_mode(callback.message, state, edit=True)

    @router.message(LotteryCreateStates.draw_value, F.text, ~F.text.startswith("/"))
    async def wizard_draw_value(message: Message, state: FSMContext) -> None:
        data = await state.get_data()
        mode = data.get("draw_mode")
        raw = (message.text or "").strip()
        if mode == "count":
            try:
                target = int(raw)
                if target < int(data.get("winner_count", 1)):
                    await message.reply("满员开奖人数不能小于中奖人数，请重新输入。")
                    return
            except ValueError:
                await message.reply("请输入正整数。")
                return
            await state.update_data(target_count=target)
        elif mode == "time":
            draw_dt = parse_draw_time(raw, tz_name=default_timezone)
            if not draw_dt:
                await message.reply(
                    "时间格式无效或早于当前时间，请重新输入（如 <code>22:00</code>、<code>1h</code> 或 <code>2026-12-01 21:00</code>）。",
                    parse_mode="HTML",
                )
                return
            await state.update_data(draw_at=draw_dt.isoformat())

        await _ask_requirement_mode(message, state, edit=False)

    async def _ask_requirement_mode(
        msg: Message, state: FSMContext, edit: bool = False
    ) -> None:
        await state.set_state(LotteryCreateStates.requirement_mode)
        data = await state.get_data()
        req_in_chat = bool(data.get("req_in_chat", True))
        req_min_msgs = int(data.get("req_min_msgs", 0))
        req_min_days = int(data.get("req_min_days", 7))
        req_channel = data.get("req_channel_id")

        chat_label = "✅ 仅限本群成员（点此切换）" if req_in_chat else "⬜ 仅限本群成员（当前：无限制）"
        msgs_label = (
            f"✅ 活跃门槛：近 {req_min_days} 天 ≥ {req_min_msgs} 条（重设）"
            if req_min_msgs > 0
            else "💬 设置活跃发言门槛（近 N 天 ≥ M 条）"
        )
        chan_label = (
            f"✅ 频道门槛：{req_channel}（重设）"
            if req_channel
            else "📢 设置必须关注指定频道"
        )

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=chat_label, callback_data="lotw_req:toggle_chat")],
                [InlineKeyboardButton(text=msgs_label, callback_data="lotw_req:msgs")],
                [InlineKeyboardButton(text=chan_label, callback_data="lotw_req:channel")],
                [InlineKeyboardButton(text="➡️ 完成门槛配置，进入确认", callback_data="lotw_req:done")],
            ]
        )
        text = "第 5 步：配置<b>参与门槛</b>（可自由组合多项条件）："
        if edit:
            await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.reply(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(LotteryCreateStates.requirement_mode, F.data.startswith("lotw_req:"))
    async def wizard_req_mode(callback: CallbackQuery, state: FSMContext) -> None:
        req = (callback.data or "").split(":", 1)[1]
        await callback.answer()
        data = await state.get_data()
        if req == "toggle_chat":
            cur = bool(data.get("req_in_chat", True))
            await state.update_data(req_in_chat=not cur)
            await _ask_requirement_mode(callback.message, state, edit=True)
        elif req == "msgs":
            await state.update_data(req_kind="msgs")
            await state.set_state(LotteryCreateStates.requirement_value)
            await callback.message.edit_text(
                "请输入「天数 发言条数」，用空格隔开（例如 <code>7 10</code> 表示近 7 天发言 ≥ 10 条；输入 <code>0</code> 清除此门槛）：",
                parse_mode="HTML",
            )
        elif req == "channel":
            await state.update_data(req_kind="channel")
            await state.set_state(LotteryCreateStates.requirement_value)
            await callback.message.edit_text(
                "请输入频道用户名或 ID（例如 <code>@your_channel</code>，需先将本 Bot 拉入该频道；输入 <code>无</code> 清除此门槛）：",
                parse_mode="HTML",
            )
        elif req == "done":
            await _show_confirm(callback.message, state, edit=True)

    @router.message(LotteryCreateStates.requirement_value, F.text, ~F.text.startswith("/"))
    async def wizard_req_value(message: Message, state: FSMContext) -> None:
        data = await state.get_data()
        req_kind = data.get("req_kind")
        raw = (message.text or "").strip()
        if req_kind == "msgs":
            if raw in {"0", "无", "clear"}:
                await state.update_data(req_min_msgs=0, req_min_days=7)
            else:
                parts = raw.split()
                try:
                    if len(parts) != 2:
                        raise ValueError
                    days, min_msgs = int(parts[0]), int(parts[1])
                    if not (1 <= days <= 90 and 1 <= min_msgs <= 5000):
                        raise ValueError
                except ValueError:
                    await message.reply("格式错误，请输入两个正整数，例如：<code>7 10</code>（或 <code>0</code> 清除）", parse_mode="HTML")
                    return
                await state.update_data(req_min_days=days, req_min_msgs=min_msgs)
        elif req_kind == "channel":
            if raw in {"无", "0", "clear"}:
                await state.update_data(req_channel_id=None)
            else:
                if not (raw.startswith("@") or raw.lstrip("-").isdigit()):
                    await message.reply("请输入合法的频道用户名（以 @ 开头）或数字 ID（或回复 <code>无</code> 清除）。", parse_mode="HTML")
                    return
                await state.update_data(req_channel_id=raw)
        await _ask_requirement_mode(message, state, edit=False)

    async def _show_confirm(msg: Message, state: FSMContext, edit: bool = False) -> None:
        data = await state.get_data()
        await state.set_state(LotteryCreateStates.confirm)
        preview = (
            "📋 <b>请确认抽奖配置</b>\n\n"
            f"🎁 奖品：{html.escape(data['prize_title'])}\n"
            f"📝 说明：{html.escape(data.get('prize_desc') or '无')}\n"
            f"🏆 中奖人数：{data['winner_count']} 人\n"
            f"⏱ 开奖模式：{data['draw_mode']}\n"
            f"🔑 发言门槛：{data.get('req_min_msgs', 0)} 条 / {data.get('req_min_days', 7)} 天\n"
            f"📢 频道门槛：{data.get('req_channel_id') or '无'}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="🚀 发布到群内", callback_data="lotw_pub:yes"),
                    InlineKeyboardButton(text="❌ 取消", callback_data="lotw_pub:no"),
                ]
            ]
        )
        if edit:
            await msg.edit_text(preview, parse_mode="HTML", reply_markup=kb)
        else:
            await msg.reply(preview, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(LotteryCreateStates.confirm, F.data.startswith("lotw_pub:"))
    async def wizard_publish(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        action = (callback.data or "").split(":", 1)[1]
        data = await state.get_data()
        await state.clear()
        if action != "yes" or not callback.from_user:
            await callback.answer("已取消")
            await callback.message.edit_text("已取消发布抽奖。")
            return

        target_chat_id = int(data["target_chat_id"])
        if not await is_chat_admin(bot, target_chat_id, callback.from_user.id):
            await callback.answer("⛔ 你已不是该群管理员，或我已不在该群", show_alert=True)
            await callback.message.edit_text("发布失败：目标群权限已变化，请重新创建。")
            return
        if data.get("draw_mode") == "time" and data.get("draw_at"):
            draw_dt = datetime.fromisoformat(data["draw_at"])
            if draw_dt <= datetime.now(draw_dt.tzinfo):
                await callback.answer("开奖时间已过，请重新创建", show_alert=True)
                await callback.message.edit_text("发布失败：你选的开奖时间已经过了，请重新创建。")
                return

        lottery = await lottery_service.repo.create_lottery(
            chat_id=target_chat_id,
            creator_id=callback.from_user.id,
            prize_title=data["prize_title"],
            prize_desc=data.get("prize_desc", ""),
            winner_count=int(data["winner_count"]),
            draw_mode=data["draw_mode"],
            draw_at=data.get("draw_at"),
            target_count=data.get("target_count"),
            req_in_chat=bool(data.get("req_in_chat", True)),
            req_channel_id=data.get("req_channel_id"),
            req_min_msgs=int(data.get("req_min_msgs", 0)),
            req_min_days=int(data.get("req_min_days", 7)),
        )
        card_html = lottery_service.format_card_html(lottery, participant_count=0)
        try:
            sent = await bot.send_message(
                chat_id=lottery.chat_id,
                text=card_html,
                parse_mode="HTML",
                reply_markup=build_lottery_card_keyboard(lottery, 0),
            )
        except Exception as exc:
            await lottery_service.cancel_lottery(lottery.id)
            await callback.answer("发布失败", show_alert=True)
            await callback.message.edit_text(
                f"发布失败：无法向目标群发送抽奖卡片（{html.escape(str(exc))[:120]}），已自动撤销。",
                parse_mode="HTML",
            )
            return
        await lottery_service.repo.set_message_id(lottery.id, sent.message_id)
        if lottery.draw_mode == "time":
            scheduler.schedule_lottery_draw(lottery)

        await callback.answer("发布成功！")
        await callback.message.edit_text(
            f"✅ 抽奖 <b>#{lottery.id}</b> 已成功发布到目标群组！",
            parse_mode="HTML",
        )

    @router.callback_query(F.data.startswith("lot_join:"))
    async def cb_lottery_join(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.from_user or not callback.data:
            await callback.answer()
            return
        try:
            lottery_id = int(callback.data.split(":", 1)[1])
        except ValueError:
            await callback.answer("无效的抽奖 ID")
            return

        async def _check_member(chat_ref: int | str, uid: int) -> bool:
            try:
                m = await bot.get_chat_member(chat_ref, uid)
                return m.status in {
                    ChatMemberStatus.CREATOR,
                    ChatMemberStatus.ADMINISTRATOR,
                    ChatMemberStatus.MEMBER,
                    ChatMemberStatus.RESTRICTED,
                }
            except Exception:
                return False

        user = callback.from_user
        result = await lottery_service.join_lottery(
            lottery_id=lottery_id,
            user_id=user.id,
            display_name=user.full_name,
            username=user.username or "",
            check_member_fn=_check_member,
        )
        await callback.answer(result.message, show_alert=not result.ok)

        if not result.ok:
            return

        if result.should_auto_draw:
            await execute_lottery_draw_and_notify(
                bot=bot,
                lottery_service=lottery_service,
                throttler=throttler,
                scheduler=scheduler,
                lottery_id=lottery_id,
            )
            return

        # 节流/防抖刷新群内按钮人数，避免高频点击触发 FloodWait
        async def _refresh_card() -> None:
            latest = await lottery_service.repo.get_lottery(lottery_id)
            if not latest or latest.status != "active" or not latest.message_id:
                return
            cnt = await lottery_service.repo.get_participant_count(lottery_id)
            await bot.edit_message_text(
                chat_id=latest.chat_id,
                message_id=latest.message_id,
                text=lottery_service.format_card_html(latest, cnt),
                parse_mode="HTML",
                reply_markup=build_lottery_card_keyboard(latest, cnt),
            )

        throttler.schedule_refresh(lottery_id, _refresh_card)

    @router.callback_query(F.data.startswith("lot_draw:"))
    async def cb_lottery_manual_draw(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.from_user or not callback.message or not callback.data:
            await callback.answer()
            return
        lottery_id = int(callback.data.split(":", 1)[1])
        lottery = await lottery_service.repo.get_lottery(lottery_id)
        if not lottery:
            await callback.answer("抽奖不存在", show_alert=True)
            return
        is_creator = callback.from_user.id == lottery.creator_id
        if not is_creator and not await is_chat_admin(
            bot, lottery.chat_id, callback.from_user.id
        ):
            await callback.answer("⛔ 仅抽奖发起人或本群管理员可手动提前开奖", show_alert=True)
            return
        executed = await execute_lottery_draw_and_notify(
            bot=bot,
            lottery_service=lottery_service,
            throttler=throttler,
            scheduler=scheduler,
            lottery_id=lottery_id,
        )
        if executed and (
            callback.message.chat.id != lottery.chat_id
            or callback.message.message_id != lottery.message_id
        ):
            try:
                await callback.message.edit_text(
                    f"💥 抽奖 <b>#{lottery.id}</b>（{html.escape(lottery.prize_title)}）已完成开奖。",
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(
                                    text="📋 查看我的进行中抽奖",
                                    callback_data="menu:my_lotteries",
                                ),
                                InlineKeyboardButton(
                                    text="⬅️ 返回主菜单",
                                    callback_data="menu:home",
                                ),
                            ]
                        ]
                    ),
                )
            except TelegramBadRequest:
                pass
        await callback.answer("💥 已开奖！" if executed else "该抽奖已结束")

    @router.callback_query(F.data.startswith("lot_cancel:"))
    async def cb_lottery_cancel(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.from_user or not callback.message or not callback.data:
            await callback.answer()
            return
        lottery_id = int(callback.data.split(":", 1)[1])
        lottery = await lottery_service.repo.get_lottery(lottery_id)
        if not lottery:
            await callback.answer("抽奖不存在", show_alert=True)
            return
        is_creator = callback.from_user.id == lottery.creator_id
        if not is_creator and not await is_chat_admin(
            bot, lottery.chat_id, callback.from_user.id
        ):
            await callback.answer("⛔ 仅抽奖发起人或本群管理员可取消抽奖", show_alert=True)
            return

        cancelled = await lottery_service.cancel_lottery(lottery_id)
        if not cancelled:
            await callback.answer("该抽奖已结束或已取消")
            return
        throttler.cancel(lottery_id)
        scheduler.cancel_lottery_job(lottery_id)
        updated = await lottery_service.repo.get_lottery(lottery_id)
        cnt = await lottery_service.repo.get_participant_count(lottery_id)
        if updated and updated.message_id:
            try:
                await bot.edit_message_text(
                    chat_id=updated.chat_id,
                    message_id=updated.message_id,
                    text=lottery_service.format_card_html(updated, cnt),
                    parse_mode="HTML",
                    reply_markup=None,
                )
            except TelegramBadRequest:
                pass
        if (
            callback.message.chat.id != lottery.chat_id
            or callback.message.message_id != lottery.message_id
        ):
            try:
                await callback.message.edit_text(
                    f"⛔ 抽奖 <b>#{lottery.id}</b>（{html.escape(lottery.prize_title)}）已取消。",
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(
                                    text="📋 查看我的进行中抽奖",
                                    callback_data="menu:my_lotteries",
                                ),
                                InlineKeyboardButton(
                                    text="⬅️ 返回主菜单",
                                    callback_data="menu:home",
                                ),
                            ]
                        ]
                    ),
                )
            except TelegramBadRequest:
                pass
        await callback.answer("已取消该抽奖")

    return router
