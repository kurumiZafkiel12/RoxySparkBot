from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)

from bot.render import FontManager, RenderPool, render_wordcloud_png
from bot.services.stats_service import PERIOD_LABELS, StatsService

if TYPE_CHECKING:
    from bot.scheduler.jobs import SchedulerManager

logger = logging.getLogger(__name__)


def build_rank_keyboard(current_period: str) -> InlineKeyboardMarkup:
    buttons = []
    for key in ("today", "week", "month", "all"):
        label = PERIOD_LABELS[key]
        text = f"• {label} •" if key == current_period else label
        buttons.append(InlineKeyboardButton(text=text, callback_data=f"rank:{key}"))
    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def build_wc_keyboard(current_period: str) -> InlineKeyboardMarkup:
    buttons = []
    for key in ("today", "week", "month"):
        label = PERIOD_LABELS[key]
        text = f"• {label} •" if key == current_period else label
        buttons.append(InlineKeyboardButton(text=text, callback_data=f"wc:{key}"))
    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def build_schedule_keyboard(current_type: str) -> InlineKeyboardMarkup:
    options = [
        ("off", "关闭定时播报"),
        ("daily", "每日 22:00 播报"),
        ("weekly", "每周日 22:00 播报"),
    ]
    rows = []
    for key, label in options:
        text = f"✅ {label}" if key == current_type else label
        rows.append([InlineKeyboardButton(text=text, callback_data=f"wcs:{key}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def is_chat_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in {
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
        }
    except Exception:
        return False


def create_stats_router(
    stats_service: StatsService,
    render_pool: RenderPool,
    font_manager: FontManager,
    scheduler: "SchedulerManager",
) -> Router:
    router = Router(name="stats")

    @router.message(Command("rank"))
    async def cmd_rank(message: Message) -> None:
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            await message.reply("请在群组中使用 /rank 查看本群发言排行榜。")
            return
        text = await stats_service.format_ranking_html(
            chat_id=message.chat.id,
            period="today",
            chat_title=message.chat.title or "",
        )
        await message.reply(
            text,
            parse_mode="HTML",
            reply_markup=build_rank_keyboard("today"),
        )

    @router.callback_query(F.data.startswith("rank:"))
    async def cb_rank_switch(callback: CallbackQuery) -> None:
        if not callback.message or not callback.data:
            await callback.answer()
            return
        period = callback.data.split(":", 1)[1]
        if period not in PERIOD_LABELS:
            await callback.answer("无效的时间范围", show_alert=False)
            return
        chat = callback.message.chat
        text = await stats_service.format_ranking_html(
            chat_id=chat.id,
            period=period,
            chat_title=chat.title or "",
        )
        try:
            await callback.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=build_rank_keyboard(period),
            )
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                logger.warning("更新 /rank 失败: %s", exc)
        await callback.answer(f"已切换至{PERIOD_LABELS[period]}")

    @router.message(Command("wc", "wordcloud"))
    async def cmd_wordcloud(message: Message) -> None:
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            await message.reply("请在群组中使用 /wc 生成本群词云。")
            return
        freqs, top10, label = await stats_service.get_wordcloud_data(
            chat_id=message.chat.id,
            period="today",
        )
        if not freqs:
            await message.reply(
                f"☁️ {label}还没有足够的高频词汇数据，等大家多聊几句再来试试吧！",
                reply_markup=build_wc_keyboard("today"),
            )
            return
        title = f"{message.chat.title or '本群'} · {label}词云"
        png_bytes = await render_pool.run(
            render_wordcloud_png, freqs, font_manager, title
        )
        caption = stats_service.format_wordcloud_caption(
            top10, label, message.chat.title or ""
        )
        await message.reply_photo(
            photo=BufferedInputFile(png_bytes, filename="wordcloud_today.png"),
            caption=caption,
            parse_mode="HTML",
            reply_markup=build_wc_keyboard("today"),
        )

    @router.callback_query(F.data.startswith("wc:"))
    async def cb_wc_switch(callback: CallbackQuery) -> None:
        if not callback.message or not callback.data:
            await callback.answer()
            return
        period = callback.data.split(":", 1)[1]
        if period not in {"today", "week", "month"}:
            await callback.answer("无效的时间范围")
            return
        chat = callback.message.chat
        freqs, top10, label = await stats_service.get_wordcloud_data(
            chat_id=chat.id,
            period=period,
        )
        if not freqs:
            await callback.answer(f"{label}暂无足够词频数据", show_alert=True)
            return
        await callback.answer(f"正在生成{label}词云…")
        title = f"{chat.title or '本群'} · {label}词云"
        png_bytes = await render_pool.run(
            render_wordcloud_png, freqs, font_manager, title
        )
        caption = stats_service.format_wordcloud_caption(
            top10, label, chat.title or ""
        )
        media = InputMediaPhoto(
            media=BufferedInputFile(png_bytes, filename=f"wordcloud_{period}.png"),
            caption=caption,
            parse_mode="HTML",
        )
        try:
            await callback.message.edit_media(
                media=media,
                reply_markup=build_wc_keyboard(period),
            )
        except TelegramBadRequest:
            # 原消息可能是纯文本（无数据提示），改发新图
            await callback.message.answer_photo(
                photo=BufferedInputFile(png_bytes, filename=f"wordcloud_{period}.png"),
                caption=caption,
                parse_mode="HTML",
                reply_markup=build_wc_keyboard(period),
            )

    @router.message(Command("wc_schedule"))
    async def cmd_wc_schedule(message: Message, bot: Bot) -> None:
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            await message.reply("请在群组中使用 /wc_schedule 配置定时播报。")
            return
        if not message.from_user or not await is_chat_admin(
            bot, message.chat.id, message.from_user.id
        ):
            await message.reply("⛔ 仅本群管理员可配置定时发言榜与词云播报。")
            return
        sched = await stats_service.repo.get_chat_schedule(
            message.chat.id, default_tz=stats_service.default_timezone
        )
        status_map = {
            "off": "已关闭",
            "daily": f"每日 {sched.hour:02d}:{sched.minute:02d}",
            "weekly": f"每周日 {sched.hour:02d}:{sched.minute:02d}",
        }
        await message.reply(
            f"⏰ <b>词云与发言榜定时播报设置</b>\n"
            f"当前状态：<b>{status_map.get(sched.schedule_type, '已关闭')}</b>（时区：{sched.timezone}）\n"
            f"请选择播报频率：",
            parse_mode="HTML",
            reply_markup=build_schedule_keyboard(sched.schedule_type),
        )

    @router.callback_query(F.data.startswith("wcs:"))
    async def cb_wc_schedule_set(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.data or not callback.from_user:
            await callback.answer()
            return
        chat = callback.message.chat
        if not await is_chat_admin(bot, chat.id, callback.from_user.id):
            await callback.answer("⛔ 仅群管理员可修改定时播报设置", show_alert=True)
            return
        mode = callback.data.split(":", 1)[1]
        if mode not in {"off", "daily", "weekly"}:
            await callback.answer("无效模式")
            return
        sched = await stats_service.repo.set_chat_schedule(
            chat_id=chat.id,
            schedule_type=mode,
            hour=22,
            minute=0,
            weekday=6,
            timezone=stats_service.default_timezone,
        )
        scheduler.sync_chat_wordcloud_job(sched)
        status_map = {
            "off": "已关闭",
            "daily": "每日 22:00",
            "weekly": "每周日 22:00",
        }
        try:
            await callback.message.edit_text(
                f"⏰ <b>词云与发言榜定时播报设置</b>\n"
                f"当前状态：<b>{status_map[mode]}</b>（时区：{sched.timezone}）\n"
                f"设置已保存并生效 ✨",
                parse_mode="HTML",
                reply_markup=build_schedule_keyboard(mode),
            )
        except TelegramBadRequest:
            pass
        await callback.answer(f"已设置为：{status_map[mode]}")

    return router
