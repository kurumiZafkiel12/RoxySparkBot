from __future__ import annotations

import io
import logging

from aiogram import Bot, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message

from bot.render.fonts import FontManager
from bot.render.pool import RenderPool
from bot.render.quote_renderer import QuoteItem, render_quote_sticker_webp
from bot.services.avatar_cache import AvatarCache
from bot.services.quote_buffer import (
    MAX_QUOTE_TEXT_LEN,
    MAX_REPLY_PREVIEW_LEN,
    QuoteMessageBuffer,
)

logger = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 5 * 1024 * 1024  # 5MB 安全上限


def _parse_quote_args(text: str | None) -> tuple[int, bool]:
    """解析 /q 参数，返回 (条数 1..5, 是否渲染引用回复条)。"""
    if not text:
        return 1, False
    tokens = text.strip().split()[1:]
    count = 1
    include_reply = False
    for tok in tokens:
        lower = tok.lower()
        if lower == "r":
            include_reply = True
        elif lower.isdigit():
            count = max(1, min(5, int(lower)))
    return count, include_reply


def _extract_sender_info(msg: Message) -> tuple[int, str]:
    origin = getattr(msg, "forward_origin", None)
    if origin is not None:
        sender_user = getattr(origin, "sender_user", None)
        if sender_user is not None:
            return sender_user.id, sender_user.full_name
        sender_user_name = getattr(origin, "sender_user_name", None)
        if sender_user_name:
            return abs(hash(sender_user_name)) % 100000, str(sender_user_name)
        chat_origin = getattr(origin, "chat", None) or getattr(origin, "sender_chat", None)
        if chat_origin is not None:
            return chat_origin.id, getattr(chat_origin, "title", None) or "频道"
    if msg.from_user:
        return msg.from_user.id, msg.from_user.full_name
    if msg.sender_chat:
        return msg.sender_chat.id, msg.sender_chat.title or "频道"
    return 0, "匿名群友"


async def _get_author_custom_title(
    bot: Bot, chat_id: int, chat_type: str, user_id: int
) -> str:
    if chat_type not in {ChatType.GROUP, ChatType.SUPERGROUP} or user_id <= 0:
        return ""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return str(getattr(member, "custom_title", "") or "").strip()
    except Exception:
        return ""


async def _download_photo_if_small(bot: Bot, file_id: str | None) -> bytes | None:
    if not file_id:
        return None
    try:
        file_obj = await bot.get_file(file_id)
        if file_obj.file_size and file_obj.file_size > MAX_PHOTO_BYTES:
            return None
        buf = io.BytesIO()
        await bot.download(file_id, destination=buf)
        return buf.getvalue()
    except Exception as exc:
        logger.debug("下载 /q 附图失败，已忽略附图: %s", exc)
        return None


def create_quote_router(
    quote_buffer: QuoteMessageBuffer,
    avatar_cache: AvatarCache,
    render_pool: RenderPool,
    font_manager: FontManager,
) -> Router:
    router = Router(name="quote")

    @router.message(Command("q"))
    async def cmd_quote(message: Message, bot: Bot) -> None:
        target = message.reply_to_message
        if not target:
            await message.reply(
                "请<b>回复</b>一条消息再发送 <code>/q</code>（支持 <code>/q 2~5</code> 合并多条，或 <code>/q r</code> 带引用条）。",
                parse_mode="HTML",
            )
            return

        count, include_reply = _parse_quote_args(message.text)

        quote_items: list[QuoteItem] = []
        seq = (
            quote_buffer.get_sequence(
                message.chat.id, target.message_id, count, thread_id=target.message_thread_id
            )
            if count > 1
            else None
        )

        if seq:
            avatar_map: dict[int, bytes | None] = {}
            title_map: dict[int, str] = {}
            for idx, bmsg in enumerate(seq):
                if bmsg.user_id not in avatar_map:
                    avatar_map[bmsg.user_id] = await avatar_cache.get_avatar_bytes(
                        bot, bmsg.user_id
                    )
                    title_map[bmsg.user_id] = await _get_author_custom_title(
                        bot, message.chat.id, message.chat.type, bmsg.user_id
                    )
                photo_bytes = await _download_photo_if_small(bot, bmsg.photo_file_id)
                use_reply = include_reply and idx == 0
                quote_items.append(
                    QuoteItem(
                        user_id=bmsg.user_id,
                        display_name=bmsg.display_name,
                        text=bmsg.text,
                        avatar_bytes=avatar_map[bmsg.user_id],
                        author_title=title_map[bmsg.user_id],
                        reply_author=bmsg.reply_author if use_reply else "",
                        reply_text=bmsg.reply_text if use_reply else "",
                        photo_bytes=photo_bytes,
                    )
                )
        else:
            uid, name = _extract_sender_info(target)
            raw_text = (target.text or target.caption or "").strip()
            photo_id = target.photo[-1].file_id if target.photo else None
            if not raw_text and not photo_id:
                await message.reply("这条消息没有可渲染的文字或图片内容。")
                return

            reply_author = ""
            reply_text = ""
            if include_reply and target.reply_to_message:
                _, reply_author = _extract_sender_info(target.reply_to_message)
                reply_text = (
                    target.reply_to_message.text
                    or target.reply_to_message.caption
                    or "[非文本消息]"
                )[:MAX_REPLY_PREVIEW_LEN]

            avatar_bytes = await avatar_cache.get_avatar_bytes(bot, uid) if uid > 0 else None
            author_title = await _get_author_custom_title(
                bot, message.chat.id, message.chat.type, uid
            )
            photo_bytes = await _download_photo_if_small(bot, photo_id)
            quote_items.append(
                QuoteItem(
                    user_id=uid,
                    display_name=name,
                    text=raw_text[:MAX_QUOTE_TEXT_LEN],
                    avatar_bytes=avatar_bytes,
                    author_title=author_title,
                    reply_author=reply_author,
                    reply_text=reply_text,
                    photo_bytes=photo_bytes,
                )
            )

        try:
            webp_bytes = await render_pool.run(
                render_quote_sticker_webp, quote_items, font_manager
            )
            await message.reply_sticker(
                sticker=BufferedInputFile(webp_bytes, filename="roxy_quote.webp")
            )
        except Exception as exc:
            logger.exception("生成 /q 贴纸失败: %s", exc)
            await message.reply("⚠️ 生成贴纸时遇到一点小问题，请稍后再试。")

    return router
