from __future__ import annotations

from aiogram import Bot, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

HELP_TEXT = (
    "✨ <b>RoxySparkBot · 群互动与活动工具</b>\n\n"
    "📊 <b>发言统计 & 词云</b>\n"
    "• <code>/rank</code> — 发言排行榜（支持切换 今日 / 本周 / 本月 / 总榜）\n"
    "• <code>/wc</code> 或 <code>/wordcloud</code> — 生成本群高频词云 + Top 10 热词\n"
    "• <code>/wc_schedule</code> — 管理员配置定时播报（如 <code>/wc_schedule daily 21:30</code>）\n"
    "• <code>/wc_stopword</code> — 管理员管理本群自定义词云停用词\n\n"
    "🎰 <b>群抽奖系统</b>\n"
    "• <code>/lottery</code> — 管理员发起群抽奖（支持定时/满员/手动、活跃发言与频道关注门槛）\n"
    "• <code>/lottery_roster</code> — 指定 TG 用户 ID 名单定时抽奖（私聊/群内均可用）\n\n"
    "💬 <b>一键消息贴纸</b>\n"
    "• 回复消息发 <code>/q</code> — 生成深色 Telegram 气泡贴纸\n"
    "• <code>/q 2</code> ~ <code>/q 5</code> — 合并连续多条消息\n"
    "• <code>/q r</code> — 同时渲染被回复消息的引用预览条\n\n"
    "🔒 <i>隐私说明：本 Bot 仅统计发言计数与分词聚合词频，不持久化聊天原文。</i>"
)


async def _build_start_keyboard(
    bot: Bot, is_private: bool
) -> InlineKeyboardMarkup | None:
    if not is_private:
        return None
    me = await bot.get_me()
    rows = []
    if me.username:
        rows.append(
            [
                InlineKeyboardButton(
                    text="➕ 添加到群组并设为管理员",
                    url=(
                        f"https://t.me/{me.username}"
                        "?startgroup=roxy_init"
                        "&admin=manage_chat+delete_messages+pin_messages+invite_users"
                    ),
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="🎯 创建指定名单定时抽奖",
                callback_data="lot_roster_start",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def create_common_router() -> Router:
    router = Router(name="common")

    @router.message(CommandStart(deep_link=False))
    async def cmd_start(message: Message, bot: Bot) -> None:
        kb = await _build_start_keyboard(
            bot, is_private=(message.chat.type == ChatType.PRIVATE)
        )
        await message.reply(HELP_TEXT, parse_mode="HTML", reply_markup=kb)

    @router.message(Command("help"))
    async def cmd_help(message: Message, bot: Bot) -> None:
        kb = await _build_start_keyboard(
            bot, is_private=(message.chat.type == ChatType.PRIVATE)
        )
        await message.reply(HELP_TEXT, parse_mode="HTML", reply_markup=kb)

    return router
