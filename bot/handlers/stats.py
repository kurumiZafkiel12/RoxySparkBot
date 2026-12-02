from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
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


class StopwordAddState(StatesGroup):
    waiting_words = State()


def build_rank_keyboard(
    current_period: str, target_chat_id: int | None = None
) -> InlineKeyboardMarkup:
    suffix = f":{target_chat_id}" if target_chat_id is not None else ""
    buttons = []
    for key in ("today", "week", "month", "all"):
        label = PERIOD_LABELS[key]
        text = f"• {label} •" if key == current_period else label
        buttons.append(
            InlineKeyboardButton(text=text, callback_data=f"rank:{key}{suffix}")
        )
    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def build_wc_keyboard(
    current_period: str, target_chat_id: int | None = None
) -> InlineKeyboardMarkup:
    suffix = f":{target_chat_id}" if target_chat_id is not None else ""
    buttons = []
    for key in ("today", "week", "month"):
        label = PERIOD_LABELS[key]
        text = f"• {label} •" if key == current_period else label
        buttons.append(
            InlineKeyboardButton(text=text, callback_data=f"wc:{key}{suffix}")
        )
    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def format_schedule_status(
    schedule_type: str, hour: int = 22, minute: int = 0
) -> str:
    if schedule_type == "daily":
        return f"每日 {hour:02d}:{minute:02d}"
    if schedule_type == "weekly":
        return f"每周日 {hour:02d}:{minute:02d}"
    if schedule_type == "interval":
        return f"每 {max(1, int(hour or 6))} 小时自动播报"
    return "已关闭"


def build_schedule_keyboard(
    current_type: str,
    current_hour: int = 22,
    target_chat_id: int | None = None,
) -> InlineKeyboardMarkup:
    cid = str(target_chat_id) if target_chat_id is not None else "cur"
    layout: list[list[tuple[str, int, str]]] = [
        [
            ("interval", 2, "每 2 小时"),
            ("interval", 4, "每 4 小时"),
            ("interval", 6, "每 6 小时"),
        ],
        [
            ("interval", 8, "每 8 小时"),
            ("interval", 12, "每 12 小时"),
        ],
        [
            ("daily", 12, "每日 12:00"),
            ("daily", 18, "每日 18:00"),
            ("daily", 20, "每日 20:00"),
        ],
        [
            ("daily", 21, "每日 21:00"),
            ("daily", 22, "⭐ 每日 22:00"),
            ("daily", 23, "每日 23:00"),
        ],
        [
            ("weekly", 22, "每周日 22:00"),
            ("off", 22, "🔕 关闭定时"),
        ],
    ]
    rows: list[list[InlineKeyboardButton]] = []
    for row_spec in layout:
        row: list[InlineKeyboardButton] = []
        for mode, hour, label in row_spec:
            active = (mode == "off" and current_type == "off") or (
                mode == current_type and hour == current_hour
            )
            text = f"✅ {label}" if active else label
            row.append(
                InlineKeyboardButton(
                    text=text, callback_data=f"wcs:{cid}:{mode}:{hour}:0"
                )
            )
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_stopwords_keyboard(
    chat_id: int, words: list[str]
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for w in words[:24]:
        row.append(
            InlineKeyboardButton(
                text=f"❌ {w}",
                callback_data=f"sw_del:{chat_id}:{w[:20]}",
            )
        )
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(
        [
            InlineKeyboardButton(
                text="➕ 添加停用词", callback_data=f"sw_add:{chat_id}"
            )
        ]
    )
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
    async def cb_rank_switch(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.data:
            await callback.answer()
            return
        parts = callback.data.split(":")
        period = parts[1] if len(parts) >= 2 else ""
        if period not in PERIOD_LABELS:
            await callback.answer("无效的时间范围", show_alert=False)
            return
        target_chat_id: int | None = None
        if len(parts) >= 3:
            try:
                target_chat_id = int(parts[2])
            except ValueError:
                await callback.answer("无效的群组参数")
                return
            if not callback.from_user or not await is_chat_admin(
                bot, target_chat_id, callback.from_user.id
            ):
                await callback.answer("⛔ 无权查看该群排行", show_alert=True)
                return
            chat_id = target_chat_id
            chat_title = ""
        else:
            chat_id = callback.message.chat.id
            chat_title = callback.message.chat.title or ""
        text = await stats_service.format_ranking_html(
            chat_id=chat_id,
            period=period,
            chat_title=chat_title,
        )
        try:
            await callback.message.edit_text(
                text,
                parse_mode="HTML",
                reply_markup=build_rank_keyboard(period, target_chat_id=target_chat_id),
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
        png_bytes = await render_pool.run(
            render_wordcloud_png, freqs, font_manager
        )
        caption = await stats_service.format_wordcloud_report_caption(
            chat_id=message.chat.id, period="today"
        )
        await message.reply_photo(
            photo=BufferedInputFile(png_bytes, filename="wordcloud_today.png"),
            caption=caption,
            parse_mode="HTML",
            reply_markup=build_wc_keyboard("today"),
        )

    @router.callback_query(F.data.startswith("wc:"))
    async def cb_wc_switch(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.data:
            await callback.answer()
            return
        parts = callback.data.split(":")
        period = parts[1] if len(parts) >= 2 else ""
        if period not in {"today", "week", "month"}:
            await callback.answer("无效的时间范围")
            return
        target_chat_id: int | None = None
        if len(parts) >= 3:
            try:
                target_chat_id = int(parts[2])
            except ValueError:
                await callback.answer("无效的群组参数")
                return
            if not callback.from_user or not await is_chat_admin(
                bot, target_chat_id, callback.from_user.id
            ):
                await callback.answer("⛔ 无权查看该群词云", show_alert=True)
                return
            chat_id = target_chat_id
            chat_title = "群组"
        else:
            chat_id = callback.message.chat.id
            chat_title = callback.message.chat.title or "本群"
        freqs, top10, label = await stats_service.get_wordcloud_data(
            chat_id=chat_id,
            period=period,
        )
        if not freqs:
            await callback.answer(f"{label}暂无足够词频数据", show_alert=True)
            return
        await callback.answer(f"正在生成{label}词云…")
        png_bytes = await render_pool.run(
            render_wordcloud_png, freqs, font_manager
        )
        caption = await stats_service.format_wordcloud_report_caption(
            chat_id=chat_id, period=period
        )
        media = InputMediaPhoto(
            media=BufferedInputFile(png_bytes, filename=f"wordcloud_{period}.png"),
            caption=caption,
            parse_mode="HTML",
        )
        kb = build_wc_keyboard(period, target_chat_id=target_chat_id)
        try:
            await callback.message.edit_media(
                media=media,
                reply_markup=kb,
            )
        except TelegramBadRequest:
            # 原消息可能是纯文本（无数据提示），改发新图
            await callback.message.answer_photo(
                photo=BufferedInputFile(png_bytes, filename=f"wordcloud_{period}.png"),
                caption=caption,
                parse_mode="HTML",
                reply_markup=kb,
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

        # 支持快捷参数：/wc_schedule daily 22:05 | /wc_schedule weekly 22:00 | /wc_schedule interval 6 | /wc_schedule off
        args = (message.text or "").split()[1:]
        if args:
            mode = args[0].lower()
            if mode == "off":
                sched = await stats_service.repo.set_chat_schedule(
                    chat_id=message.chat.id,
                    schedule_type="off",
                    timezone=stats_service.default_timezone,
                )
                scheduler.sync_chat_wordcloud_job(sched)
                await message.reply("✅ 已关闭本群定时词云与活跃榜播报。")
                return
            if mode == "interval":
                hours = 6
                if len(args) >= 2:
                    try:
                        hours = int(args[1].rstrip("hH"))
                        if not (1 <= hours <= 24):
                            raise ValueError
                    except ValueError:
                        await message.reply(
                            "间隔小时数需为 1~24 的整数，例如：<code>/wc_schedule interval 6</code>。",
                            parse_mode="HTML",
                        )
                        return
                sched = await stats_service.repo.set_chat_schedule(
                    chat_id=message.chat.id,
                    schedule_type="interval",
                    hour=hours,
                    minute=0,
                    weekday=6,
                    timezone=stats_service.default_timezone,
                )
                scheduler.sync_chat_wordcloud_job(sched)
                await message.reply(
                    f"✅ 已设置定时播报：<b>{format_schedule_status(sched.schedule_type, sched.hour, sched.minute)}</b>（时区：{sched.timezone}）",
                    parse_mode="HTML",
                )
                return
            if mode in {"daily", "weekly"}:
                hour, minute = 22, 0
                if len(args) >= 2 and ":" in args[1]:
                    try:
                        h_s, m_s = args[1].split(":", 1)
                        hour, minute = int(h_s), int(m_s)
                        if not (0 <= hour <= 23 and 0 <= minute <= 59):
                            raise ValueError
                    except ValueError:
                        await message.reply(
                            "时间格式错误，请使用 <code>HH:MM</code>（如 <code>/wc_schedule daily 22:05</code>）。",
                            parse_mode="HTML",
                        )
                        return
                sched = await stats_service.repo.set_chat_schedule(
                    chat_id=message.chat.id,
                    schedule_type=mode,
                    hour=hour,
                    minute=minute,
                    weekday=6,
                    timezone=stats_service.default_timezone,
                )
                scheduler.sync_chat_wordcloud_job(sched)
                desc = format_schedule_status(mode, hour, minute)
                await message.reply(
                    f"✅ 已设置定时播报：<b>{desc}</b>（时区：{sched.timezone}）",
                    parse_mode="HTML",
                )
                return

        sched = await stats_service.repo.get_chat_schedule(
            message.chat.id, default_tz=stats_service.default_timezone
        )
        await message.reply(
            f"⏰ <b>词云与活跃榜定时播报设置</b>\n"
            f"当前状态：<b>{format_schedule_status(sched.schedule_type, sched.hour, sched.minute)}</b>（时区：{sched.timezone}）\n"
            f"点击下方按钮一键切换，或发送 <code>/wc_schedule daily 22:05</code> / <code>/wc_schedule interval 3</code> 自定义：",
            parse_mode="HTML",
            reply_markup=build_schedule_keyboard(
                sched.schedule_type, sched.hour, target_chat_id=message.chat.id
            ),
        )

    @router.message(Command("wc_stopword"))
    async def cmd_wc_stopword(message: Message, bot: Bot) -> None:
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            await message.reply("请在群组中使用 /wc_stopword 管理本群词云停用词。")
            return
        if not message.from_user or not await is_chat_admin(
            bot, message.chat.id, message.from_user.id
        ):
            await message.reply("⛔ 仅本群管理员可管理自定义停用词。")
            return

        parts = (message.text or "").split(maxsplit=2)
        if len(parts) < 2 or parts[1].lower() == "list":
            words = sorted(await stats_service.repo.list_chat_stopwords(message.chat.id))
            desc = (
                "点击下方词条即可一键移除，或点击「➕ 添加停用词」新增："
                if words
                else "本群暂无自定义停用词，点击下方按钮一键添加："
            )
            await message.reply(
                f"🚫 <b>本群自定义词云停用词（共 {len(words)} 个）</b>\n{desc}",
                parse_mode="HTML",
                reply_markup=build_stopwords_keyboard(message.chat.id, words),
            )
            return

        action = parts[1].lower()
        target_word = parts[2].strip() if len(parts) >= 3 else ""
        if not target_word or len(target_word) > 32:
            await message.reply("请指定 1~32 字的词汇，例如：<code>/wc_stopword add 签到</code>", parse_mode="HTML")
            return

        if action == "add":
            added = await stats_service.repo.add_chat_stopword(message.chat.id, target_word)
            await message.reply(
                f"✅ 已将 <code>{target_word}</code> 加入本群词云停用词。"
                if added
                else f"<code>{target_word}</code> 已在停用词列表中。",
                parse_mode="HTML",
            )
        elif action in {"del", "remove"}:
            removed = await stats_service.repo.remove_chat_stopword(message.chat.id, target_word)
            await message.reply(
                f"✅ 已移除停用词 <code>{target_word}</code>。"
                if removed
                else f"停用词列表中未找到 <code>{target_word}</code>。",
                parse_mode="HTML",
            )
        else:
            await message.reply(
                "用法：<code>/wc_stopword list</code> / <code>add 词</code> / <code>del 词</code>",
                parse_mode="HTML",
            )

    @router.callback_query(F.data.startswith("sw_del:"))
    async def cb_stopword_del(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.data or not callback.from_user:
            await callback.answer()
            return
        parts = callback.data.split(":", 2)
        if len(parts) != 3:
            await callback.answer()
            return
        target_chat_id = int(parts[1])
        word = parts[2]
        if not await is_chat_admin(bot, target_chat_id, callback.from_user.id):
            await callback.answer("⛔ 仅群管理员可修改停用词", show_alert=True)
            return
        await stats_service.repo.remove_chat_stopword(target_chat_id, word)
        words = sorted(await stats_service.repo.list_chat_stopwords(target_chat_id))
        try:
            await callback.message.edit_text(
                f"🚫 <b>本群自定义词云停用词（共 {len(words)} 个）</b>\n"
                f"已移除 <code>{word}</code>，继续点击可管理：",
                parse_mode="HTML",
                reply_markup=build_stopwords_keyboard(target_chat_id, words),
            )
        except TelegramBadRequest:
            pass
        await callback.answer(f"已移除：{word}")

    @router.callback_query(F.data.startswith("sw_add:"))
    async def cb_stopword_add_prompt(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        if not callback.message or not callback.data or not callback.from_user:
            await callback.answer()
            return
        target_chat_id = int(callback.data.split(":", 1)[1])
        if not await is_chat_admin(bot, target_chat_id, callback.from_user.id):
            await callback.answer("⛔ 仅群管理员可添加停用词", show_alert=True)
            return
        await state.set_state(StopwordAddState.waiting_words)
        await state.update_data(
            sw_target_chat_id=target_chat_id, sw_owner_id=callback.from_user.id
        )
        await callback.answer()
        await callback.message.reply(
            "请直接回复要屏蔽的词（支持空格或逗号分隔多个词，随时发 /cancel 取消）："
        )

    @router.message(StopwordAddState.waiting_words, F.text, ~F.text.startswith("/"))
    async def msg_stopword_add_receive(message: Message, state: FSMContext) -> None:
        data = await state.get_data()
        if message.from_user and data.get("sw_owner_id") != message.from_user.id:
            return
        target_chat_id = int(data["sw_target_chat_id"])
        raw = (message.text or "").strip()
        await state.clear()
        if not raw or raw.startswith("/"):
            await message.reply("已取消添加停用词。")
            return
        added_words = []
        for token in raw.replace("，", " ").replace(",", " ").split():
            w = token.strip()
            if 1 <= len(w) <= 32:
                if await stats_service.repo.add_chat_stopword(target_chat_id, w):
                    added_words.append(w)
        words = sorted(await stats_service.repo.list_chat_stopwords(target_chat_id))
        await message.reply(
            f"✅ 已添加 {len(added_words)} 个停用词（当前共 {len(words)} 个）：",
            reply_markup=build_stopwords_keyboard(target_chat_id, words),
        )

    @router.callback_query(F.data.startswith("wcs:"))
    async def cb_wc_schedule_set(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.data or not callback.from_user:
            await callback.answer()
            return
        parts = callback.data.split(":")
        # 兼容新格式 wcs:<chat_id|cur>:<mode>:<hour>:<minute> 与旧格式 wcs:<mode>
        if len(parts) == 5:
            target_chat_id = (
                callback.message.chat.id if parts[1] == "cur" else int(parts[1])
            )
            mode = parts[2]
            hour = int(parts[3])
            minute = int(parts[4])
        else:
            target_chat_id = callback.message.chat.id
            mode = parts[1]
            hour, minute = 22, 0

        if not await is_chat_admin(bot, target_chat_id, callback.from_user.id):
            await callback.answer("⛔ 仅群管理员可修改定时播报设置", show_alert=True)
            return
        if mode not in {"off", "daily", "weekly", "interval"}:
            await callback.answer("无效模式")
            return
        sched = await stats_service.repo.set_chat_schedule(
            chat_id=target_chat_id,
            schedule_type=mode,
            hour=hour,
            minute=minute,
            weekday=6,
            timezone=stats_service.default_timezone,
        )
        scheduler.sync_chat_wordcloud_job(sched)
        status_desc = format_schedule_status(mode, hour, minute)
        try:
            await callback.message.edit_text(
                f"⏰ <b>词云与活跃榜定时播报设置</b>\n"
                f"当前状态：<b>{status_desc}</b>（时区：{sched.timezone}）\n"
                f"设置已保存并生效 ✨",
                parse_mode="HTML",
                reply_markup=build_schedule_keyboard(
                    mode, hour, target_chat_id=target_chat_id
                ),
            )
        except TelegramBadRequest:
            pass
        await callback.answer(f"已设置为：{status_desc}")

    return router
