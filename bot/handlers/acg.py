from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.db.acg_repo import AcgRepo, AcgSubscription
from bot.handlers.stats import is_chat_admin
from bot.services.acg_service import AcgService

if TYPE_CHECKING:
    from bot.scheduler.jobs import SchedulerManager

logger = logging.getLogger(__name__)


def format_acg_schedule_status(sub: AcgSubscription) -> str:
    if sub.schedule_type == "daily":
        return f"每日 {sub.hour:02d}:{sub.minute:02d}"
    if sub.schedule_type == "interval":
        return f"每 {max(1, int(sub.hour or 6))} 小时自动推送"
    return "已关闭"


def build_acg_view_keyboard(current_cat: str) -> InlineKeyboardMarkup:
    tabs = [
        ("anime", "📺 动漫"),
        ("manga", "📚 漫画"),
        ("game", "🎮 游戏"),
    ]
    tab_row = [
        InlineKeyboardButton(
            text=f"• {label} •" if key == current_cat else label,
            callback_data=f"acg:view:{key}",
        )
        for key, label in tabs
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            tab_row,
            [InlineKeyboardButton(text="⚙️ 定时推送设置", callback_data="acg:cfg")],
        ]
    )


def build_acg_config_keyboard(sub: AcgSubscription) -> InlineKeyboardMarkup:
    def _cat_btn(key: str, label: str, enabled: bool) -> InlineKeyboardButton:
        mark = "✅" if enabled else "⬜"
        return InlineKeyboardButton(text=f"{mark} {label}", callback_data=f"acg:tog:{key}")

    def _sch_btn(mode: str, hour: int, label: str) -> InlineKeyboardButton:
        active = (mode == "off" and sub.schedule_type == "off") or (
            mode == sub.schedule_type and hour == sub.hour
        )
        text = f"✅ {label}" if active else label
        return InlineKeyboardButton(text=text, callback_data=f"acg:sch:{mode}:{hour}")

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _cat_btn("anime", "动漫", sub.cat_anime),
                _cat_btn("manga", "漫画", sub.cat_manga),
                _cat_btn("game", "游戏", sub.cat_game),
            ],
            [
                _sch_btn("interval", 6, "每 6 小时"),
                _sch_btn("interval", 12, "每 12 小时"),
            ],
            [
                _sch_btn("daily", 9, "每日 09:00"),
                _sch_btn("daily", 12, "⭐ 每日 12:00"),
            ],
            [
                _sch_btn("daily", 18, "每日 18:00"),
                _sch_btn("daily", 21, "每日 21:00"),
            ],
            [
                _sch_btn("off", 12, "🔕 关闭推送"),
                InlineKeyboardButton(text="⬅️ 返回速报", callback_data="acg:view:anime"),
            ],
        ]
    )


def _format_acg_config_text(sub: AcgSubscription) -> str:
    cats = []
    if sub.cat_anime:
        cats.append("动漫")
    if sub.cat_manga:
        cats.append("漫画")
    if sub.cat_game:
        cats.append("游戏")
    cat_desc = "、".join(cats) if cats else "未选择（至少勾选一项才会推送）"
    return (
        "⚙️ <b>漫游速报定时推送设置</b>\n\n"
        f"• 订阅分类：<b>{cat_desc}</b>\n"
        f"• 推送频率：<b>{format_acg_schedule_status(sub)}</b>（时区：{sub.timezone}）\n\n"
        "点击上方分类可自由开关，点击下方时间即可生效 👇"
    )


async def _can_edit_acg_config(
    bot: Bot, chat_id: int, chat_type: str, user_id: int
) -> bool:
    if chat_type == ChatType.PRIVATE:
        return True
    return await is_chat_admin(bot, chat_id, user_id)


def create_acg_router(
    acg_repo: AcgRepo,
    acg_service: AcgService,
    scheduler: "SchedulerManager",
) -> Router:
    router = Router(name="acg")

    @router.message(Command("acg"))
    async def cmd_acg(message: Message) -> None:
        text = await acg_service.build_category_html("anime")
        await message.reply(
            text,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=build_acg_view_keyboard("anime"),
        )

    @router.callback_query(F.data.startswith("acg:view:"))
    async def cb_acg_view(callback: CallbackQuery) -> None:
        if not callback.message or not callback.data:
            await callback.answer()
            return
        cat = callback.data.split(":")[2]
        if cat not in {"anime", "manga", "game"}:
            await callback.answer("无效分类")
            return
        await callback.answer("正在加载速报…")
        text = await acg_service.build_category_html(cat)
        try:
            await callback.message.edit_text(
                text,
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=build_acg_view_keyboard(cat),
            )
        except TelegramBadRequest:
            pass

    @router.callback_query(F.data == "acg:cfg")
    async def cb_acg_cfg(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        chat = callback.message.chat
        if not await _can_edit_acg_config(
            bot, chat.id, chat.type, callback.from_user.id
        ):
            await callback.answer("⛔ 群内仅管理员可修改定时推送设置", show_alert=True)
            return
        sub = await acg_repo.get_subscription(
            chat.id, default_tz=acg_service.default_timezone
        )
        try:
            await callback.message.edit_text(
                _format_acg_config_text(sub),
                parse_mode="HTML",
                reply_markup=build_acg_config_keyboard(sub),
            )
        except TelegramBadRequest:
            pass
        await callback.answer()

    @router.callback_query(F.data.startswith("acg:tog:"))
    async def cb_acg_toggle(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        chat = callback.message.chat
        if not await _can_edit_acg_config(
            bot, chat.id, chat.type, callback.from_user.id
        ):
            await callback.answer("⛔ 群内仅管理员可修改定时推送设置", show_alert=True)
            return
        cat = callback.data.split(":")[2]
        sub = await acg_repo.get_subscription(
            chat.id, default_tz=acg_service.default_timezone
        )
        if cat == "anime":
            sub = replace(sub, cat_anime=not sub.cat_anime)
        elif cat == "manga":
            sub = replace(sub, cat_manga=not sub.cat_manga)
        elif cat == "game":
            sub = replace(sub, cat_game=not sub.cat_game)
        else:
            await callback.answer("无效分类")
            return
        await acg_repo.save_subscription(sub)
        scheduler.sync_acg_job(sub)
        try:
            await callback.message.edit_text(
                _format_acg_config_text(sub),
                parse_mode="HTML",
                reply_markup=build_acg_config_keyboard(sub),
            )
        except TelegramBadRequest:
            pass
        await callback.answer("已更新订阅分类")

    @router.callback_query(F.data.startswith("acg:sch:"))
    async def cb_acg_schedule(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        chat = callback.message.chat
        if not await _can_edit_acg_config(
            bot, chat.id, chat.type, callback.from_user.id
        ):
            await callback.answer("⛔ 群内仅管理员可修改定时推送设置", show_alert=True)
            return
        parts = callback.data.split(":")
        if len(parts) != 4:
            await callback.answer()
            return
        mode = parts[2]
        if mode not in {"off", "daily", "interval"}:
            await callback.answer("无效模式")
            return
        hour = int(parts[3])
        sub = await acg_repo.get_subscription(
            chat.id, default_tz=acg_service.default_timezone
        )
        sub = replace(sub, schedule_type=mode, hour=hour, minute=0)
        await acg_repo.save_subscription(sub)
        scheduler.sync_acg_job(sub)
        try:
            await callback.message.edit_text(
                _format_acg_config_text(sub),
                parse_mode="HTML",
                reply_markup=build_acg_config_keyboard(sub),
            )
        except TelegramBadRequest:
            pass
        await callback.answer(f"已设置为：{format_acg_schedule_status(sub)}")

    return router
