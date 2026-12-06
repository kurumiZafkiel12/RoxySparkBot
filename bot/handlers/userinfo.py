from __future__ import annotations

import html
import logging

from aiogram import Bot, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import Message

from bot.db.stats_repo import StatsRepo

logger = logging.getLogger(__name__)


def format_user_info_html(
    *,
    user_id: int,
    first_name: str,
    last_name: str | None = None,
    username: str | None = None,
    language_code: str | None = None,
    is_bot: bool = False,
    custom_title: str | None = None,
    chat_id: int | None = None,
) -> str:
    """将 Telegram 用户信息格式化为简洁中文卡片（ID 可一键点击复制）。"""
    lines: list[str] = []
    if username:
        lines.append(f"@{html.escape(username)}")
    else:
        lines.append("用户名：未设置")

    lines.append(f"用户 ID：<code>{user_id}</code>")
    lines.append(f"名字：{html.escape(first_name or '未知')}")
    if last_name:
        lines.append(f"姓氏：{html.escape(last_name)}")
    if language_code:
        lines.append(f"语言：{html.escape(language_code)}")
    if is_bot:
        lines.append("类型：机器人")
    if custom_title:
        lines.append(f"群头衔：{html.escape(custom_title)}")
    if chat_id is not None and chat_id < 0:
        lines.append(f"当前群组 ID：<code>{chat_id}</code>")
    return "\n".join(lines)


async def _fetch_user_fields_by_id(
    bot: Bot, target_uid: int, chat_id: int, is_group: bool
) -> dict | None:
    if is_group:
        try:
            member = await bot.get_chat_member(chat_id, target_uid)
            u = member.user
            return {
                "user_id": u.id,
                "first_name": u.first_name or "",
                "last_name": u.last_name,
                "username": u.username,
                "language_code": getattr(u, "language_code", None),
                "is_bot": bool(u.is_bot),
                "custom_title": getattr(member, "custom_title", None),
            }
        except Exception:
            pass
    try:
        chat = await bot.get_chat(target_uid)
        return {
            "user_id": chat.id,
            "first_name": chat.first_name or chat.title or "",
            "last_name": chat.last_name,
            "username": chat.username,
            "language_code": None,
            "is_bot": False,
            "custom_title": None,
        }
    except Exception:
        return None


def create_userinfo_router(stats_repo: StatsRepo) -> Router:
    router = Router(name="userinfo")

    @router.message(Command("id", "info"))
    async def cmd_user_info(message: Message, bot: Bot) -> None:
        is_group = message.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}
        parts = (message.text or "").strip().split(maxsplit=1)
        arg = parts[1].strip() if len(parts) > 1 else ""

        # 1. 传了参数（用户 ID 或 @username）
        if arg:
            target_uid: int | None = None
            if arg.isdigit():
                target_uid = int(arg)
            elif arg.startswith("@") and len(arg) >= 4:
                target_uid = await stats_repo.find_user_id_by_username(
                    arg, chat_id=message.chat.id if is_group else None
                )
                if target_uid is None:
                    await message.reply(
                        f"未在群记录中找到 <code>{html.escape(arg)}</code>，请直接<b>回复</b>对方消息发 <code>/id</code> 或传入数字用户 ID。",
                        parse_mode="HTML",
                    )
                    return
            else:
                await message.reply(
                    "用法：<code>/id</code>（查自己）、回复消息发 <code>/id</code>（查对方）、<code>/id 用户ID</code> 或 <code>/id @用户名</code>。",
                    parse_mode="HTML",
                )
                return

            fields = await _fetch_user_fields_by_id(
                bot, target_uid, message.chat.id, is_group
            )
            if not fields:
                await message.reply(
                    f"无法查询到用户 <code>{target_uid}</code>（对方可能不在本群或未与本 Bot 交互过）。",
                    parse_mode="HTML",
                )
                return
            await message.reply(format_user_info_html(**fields), parse_mode="HTML")
            return

        # 2. 回复了某条消息 -> 查询被回复者（优先识别转发原作者）
        target_msg = message.reply_to_message
        if target_msg is not None:
            origin = getattr(target_msg, "forward_origin", None)
            if origin is not None:
                sender_user = getattr(origin, "sender_user", None)
                if sender_user is not None:
                    await message.reply(
                        format_user_info_html(
                            user_id=sender_user.id,
                            first_name=sender_user.first_name or "",
                            last_name=sender_user.last_name,
                            username=sender_user.username,
                            language_code=getattr(sender_user, "language_code", None),
                            is_bot=bool(sender_user.is_bot),
                        ),
                        parse_mode="HTML",
                    )
                    return
                hidden_name = getattr(origin, "sender_user_name", None)
                if hidden_name:
                    await message.reply(
                        f"名字：{html.escape(str(hidden_name))}\n"
                        "用户 ID：<i>对方已开启转发隐私保护，无法获取</i>",
                        parse_mode="HTML",
                    )
                    return

            if target_msg.from_user is not None:
                u = target_msg.from_user
                custom_title: str | None = None
                if is_group:
                    try:
                        member = await bot.get_chat_member(message.chat.id, u.id)
                        custom_title = getattr(member, "custom_title", None)
                    except Exception:
                        pass
                await message.reply(
                    format_user_info_html(
                        user_id=u.id,
                        first_name=u.first_name or "",
                        last_name=u.last_name,
                        username=u.username,
                        language_code=getattr(u, "language_code", None),
                        is_bot=bool(u.is_bot),
                        custom_title=custom_title,
                    ),
                    parse_mode="HTML",
                )
                return

            if target_msg.sender_chat is not None:
                sc = target_msg.sender_chat
                await message.reply(
                    format_user_info_html(
                        user_id=sc.id,
                        first_name=sc.title or "频道/匿名群组",
                        username=sc.username,
                    ),
                    parse_mode="HTML",
                )
                return

        # 3. 裸指令 -> 查询发送者自己（群内附带当前群组 ID）
        if message.from_user is None:
            await message.reply("无法识别当前发送者信息。")
            return
        u = message.from_user
        custom_title = None
        if is_group:
            try:
                member = await bot.get_chat_member(message.chat.id, u.id)
                custom_title = getattr(member, "custom_title", None)
            except Exception:
                pass
        await message.reply(
            format_user_info_html(
                user_id=u.id,
                first_name=u.first_name or "",
                last_name=u.last_name,
                username=u.username,
                language_code=getattr(u, "language_code", None),
                is_bot=bool(u.is_bot),
                custom_title=custom_title,
                chat_id=message.chat.id if is_group else None,
            ),
            parse_mode="HTML",
        )

    return router
