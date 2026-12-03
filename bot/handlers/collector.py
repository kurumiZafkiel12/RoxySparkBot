from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.types import Message

from bot.services.quote_buffer import (
    MAX_QUOTE_TEXT_LEN,
    MAX_REPLY_PREVIEW_LEN,
    BufferedMessage,
    QuoteMessageBuffer,
)
from bot.services.stats_service import StatsService

logger = logging.getLogger(__name__)


def create_collector_router(
    stats_service: StatsService,
    quote_buffer: QuoteMessageBuffer,
) -> Router:
    """低优先级被动采集器：记录群发言统计（无原文）并写入纯内存 /q 环形缓存。"""
    router = Router(name="collector")

    @router.message(
        F.text | F.caption | F.photo | F.sticker | F.animation | F.video | F.voice
    )
    async def on_any_message(message: Message) -> None:
        if not message.from_user or message.from_user.is_bot:
            return

        raw_text = (message.text or message.caption or "").strip()
        photo_id = message.photo[-1].file_id if message.photo else None

        # 1. 写入纯内存环形缓冲（用于 /q 2~5，不落盘；跳过以 / 开头的命令）
        if (raw_text or photo_id) and not raw_text.startswith("/"):
            reply_author = ""
            reply_text = ""
            if message.reply_to_message:
                if message.reply_to_message.from_user:
                    reply_author = message.reply_to_message.from_user.full_name
                elif message.reply_to_message.sender_chat:
                    reply_author = message.reply_to_message.sender_chat.title or "频道"
                reply_text = (
                    message.reply_to_message.text
                    or message.reply_to_message.caption
                    or "[非文本消息]"
                )[:MAX_REPLY_PREVIEW_LEN]

            quote_buffer.push(
                message.chat.id,
                BufferedMessage(
                    message_id=message.message_id,
                    user_id=message.from_user.id,
                    display_name=message.from_user.full_name,
                    text=raw_text[:MAX_QUOTE_TEXT_LEN],
                    reply_author=reply_author,
                    reply_text=reply_text,
                    photo_file_id=photo_id,
                ),
            )

        # 2. 群内活跃发言统计（含短句/图片/贴纸，词云仅对有效文本分词，不存原文）
        if message.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP} and not raw_text.startswith("/"):
            try:
                await stats_service.repo.upsert_chat_info(
                    message.chat.id, message.chat.title or ""
                )
                await stats_service.record_group_activity(
                    chat_id=message.chat.id,
                    user_id=message.from_user.id,
                    display_name=message.from_user.full_name,
                    username=message.from_user.username or "",
                    text=raw_text,
                )
            except Exception as exc:
                logger.warning("采集发言统计失败: %s", exc)

    return router
