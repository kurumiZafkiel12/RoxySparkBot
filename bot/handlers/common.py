from __future__ import annotations

import html
from typing import TYPE_CHECKING

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import (
    ChatMemberUpdatedFilter,
    Command,
    CommandStart,
    IS_MEMBER,
    IS_NOT_MEMBER,
    StateFilter,
)
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.handlers.lottery import render_group_lottery_panel
from bot.handlers.stats import (
    build_rank_keyboard,
    build_schedule_keyboard,
    build_stopwords_keyboard,
    build_wc_keyboard,
    format_schedule_status,
    is_chat_admin,
)
from bot.render import FontManager, RenderPool, render_wordcloud_png
from bot.services.fortune_service import format_fortune_html, generate_daily_fortune
from bot.services.lottery_service import LotteryService
from bot.services.stats_service import StatsService
from bot.version import __version__, format_version_html

if TYPE_CHECKING:
    from bot.scheduler.jobs import SchedulerManager

PRIVATE_HOME_TEXT = (
    f"✨ <b>RoxySparkBot v{__version__} · 群互动与活动控制台</b>\n\n"
    "专注群聊互动与活动玩法（不涉及群管），点下方按钮直接开玩 👇\n\n"
    "• <b>发起抽奖</b>：支持常规群抽奖、活跃榜前 N 名抽奖、指定 TG ID 名单抽奖\n"
    "• <b>我的群组</b>：远程查看群排行、生成圆形词云、发起抽奖与配置播报\n"
    "• <b>趣味互动</b>：回复消息发 <code>/q</code> 做贴纸，发 <code>/fortune</code> 测今日运势\n\n"
    "🔒 <i>隐私说明：仅统计发言计数与聚合词频，不持久化聊天原文。</i>"
)

GROUP_HOME_TEXT = (
    f"✨ <b>RoxySparkBot v{__version__} · 群互动面板</b>\n\n"
    "点下方按钮即可使用本群排行、词云、今日运势与抽奖活动 👇"
)

PRIVATE_HELP_TEXT = (
    f"📖 <b>RoxySparkBot v{__version__} 指令速查（私聊）</b>\n\n"
    "• <code>/menu</code> — 打开控制台主菜单\n"
    "• <code>/lottery</code> — 发起抽奖（常规群抽奖 / 活跃榜抽奖 / 指定名单抽奖）\n"
    "• <code>/fortune</code> — 抽取今日运势（每人每日一签）\n"
    "• <code>/q</code> — 回复任意消息一键生成气泡贴纸（支持 <code>/q 2~5</code>、<code>/q r</code>）\n"
    "• <code>/cancel</code> — 取消当前进行中的向导流程\n"
    "• <code>/version</code> — 查看当前版本号与最近更新内容\n\n"
    "💡 词云与排行榜周期规则：<b>周榜每周一 00:00 重算，月榜每月 1 日 00:00 重算</b>。"
)

GROUP_HELP_TEXT = (
    f"📖 <b>RoxySparkBot v{__version__} 指令速查（群组）</b>\n\n"
    "<b>群聊互动</b>\n"
    "• <code>/rank</code> — 查看本群发言排行榜（今日 / 本周 / 本月 / 总榜）\n"
    "• <code>/wc</code> — 生成本群圆形高频词云与活跃榜\n"
    "• <code>/fortune</code> — 抽取今日运势（每人每日一签）\n"
    "• <code>/q</code> — 回复消息生成气泡贴纸（支持 <code>/q 2~5</code>、<code>/q r</code>）\n"
    "• <code>/lottery</code> — 发起或查看本群抽奖（常规 / 活跃榜前 N 名 / 指定名单）\n"
    "• <code>/menu</code> — 打开本群按钮互动面板\n"
    "• <code>/version</code> — 查看当前版本号与最近更新内容\n\n"
    "<b>活动与播报配置</b>\n"
    "• <code>/wc_schedule</code> — 配置词云与活跃榜定时播报（支持多档间隔与时间点）\n"
    "• <code>/wc_stopword</code> — 配置本群词云屏蔽词\n\n"
    "💡 <i>周期说明：周榜每周一 00:00 重算，月榜每月 1 日 00:00 重算。</i>"
)

QUOTE_HELP_TEXT = (
    "💬 <b>一键气泡贴纸（/q）用法</b>\n\n"
    "• 回复任意消息发送 <code>/q</code> — 生成高清 Telegram 深色气泡贴纸（自动带群头衔徽章）\n"
    "• 回复某条消息发送 <code>/q 2</code> ~ <code>/q 5</code> — 连续合并多条消息为一张贴纸\n"
    "• 回复某条消息发送 <code>/q r</code> — 同时渲染被回复消息的引用预览条\n"
    "• 支持组合使用，例如 <code>/q 3 r</code>；支持图片消息与彩色 Emoji ✨"
)


async def build_private_home_keyboard(bot: Bot) -> InlineKeyboardMarkup:
    me = await bot.get_me()
    rows: list[list[InlineKeyboardButton]] = []
    if me.username:
        rows.append(
            [
                InlineKeyboardButton(
                    text="➕ 拉我进群一起玩",
                    url=f"https://t.me/{me.username}?startgroup=roxy_init",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="🎰 发起抽奖", callback_data="menu:pm_lottery"
            ),
            InlineKeyboardButton(
                text="📋 进行中的抽奖", callback_data="menu:my_lotteries"
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text="🏘 我的群组", callback_data="menu:my_groups"
            ),
            InlineKeyboardButton(
                text="🔮 今日运势", callback_data="menu:fortune"
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text="💬 /q 贴纸用法", callback_data="menu:quote_help"
            ),
            InlineKeyboardButton(
                text=f"📦 版本 v{__version__}", callback_data="menu:version"
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def build_group_home_keyboard(
    bot: Bot, chat_id: int
) -> InlineKeyboardMarkup:
    del bot, chat_id
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="📊 发言排行", callback_data="menu:grp_rank"),
            InlineKeyboardButton(text="☁️ 圆形词云", callback_data="menu:grp_wc"),
        ],
        [
            InlineKeyboardButton(text="🔮 今日运势", callback_data="menu:fortune"),
            InlineKeyboardButton(text="🎰 群抽奖", callback_data="menu:grp_lottery"),
        ],
        [
            InlineKeyboardButton(text="⏰ 定时播报", callback_data="menu:grp_sched"),
            InlineKeyboardButton(text="🚫 词云屏蔽词", callback_data="menu:grp_sw"),
        ],
        [
            InlineKeyboardButton(text="💬 /q 贴纸用法", callback_data="menu:quote_help"),
            InlineKeyboardButton(text=f"📦 版本 v{__version__}", callback_data="menu:version"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def create_common_router(
    stats_service: StatsService,
    lottery_service: LotteryService,
    render_pool: RenderPool,
    font_manager: FontManager,
    scheduler: "SchedulerManager",
) -> Router:
    router = Router(name="common")

    @router.my_chat_member(ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
    async def on_added_to_group(event: ChatMemberUpdated, bot: Bot) -> None:
        if event.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return
        await stats_service.repo.upsert_chat_info(
            event.chat.id, event.chat.title or ""
        )
        kb = await build_group_home_keyboard(bot, event.chat.id)
        try:
            await bot.send_message(
                chat_id=event.chat.id,
                text=(
                    f"✨ <b>RoxySparkBot 已加入 {html.escape(event.chat.title or '本群')}！</b>\n\n"
                    "点下方按钮就能直接看发言榜、生成词云、发起抽奖，无需背指令 👇"
                ),
                parse_mode="HTML",
                reply_markup=kb,
            )
        except Exception:
            pass

    @router.message(StateFilter("*"), Command("cancel"))
    async def cmd_cancel_global(message: Message, state: FSMContext) -> None:
        if await state.get_state() is not None:
            await state.clear()
            await message.reply("已取消当前进行中的向导流程。")
        else:
            await message.reply("当前没有进行中的流程。")

    @router.message(CommandStart(deep_link=False))
    @router.message(Command("menu"))
    async def cmd_home(message: Message, bot: Bot, state: FSMContext) -> None:
        await state.clear()
        if message.chat.type == ChatType.PRIVATE:
            kb = await build_private_home_keyboard(bot)
            await message.reply(PRIVATE_HOME_TEXT, parse_mode="HTML", reply_markup=kb)
        else:
            await stats_service.repo.upsert_chat_info(
                message.chat.id, message.chat.title or ""
            )
            kb = await build_group_home_keyboard(bot, message.chat.id)
            await message.reply(GROUP_HOME_TEXT, parse_mode="HTML", reply_markup=kb)

    @router.message(Command("help"))
    async def cmd_help(message: Message, state: FSMContext) -> None:
        await state.clear()
        text = (
            PRIVATE_HELP_TEXT
            if message.chat.type == ChatType.PRIVATE
            else GROUP_HELP_TEXT
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ 打开主菜单", callback_data="menu:home")]
            ]
        )
        await message.reply(text, parse_mode="HTML", reply_markup=kb)

    @router.message(Command("version"))
    async def cmd_version(message: Message) -> None:
        await message.reply(format_version_html(), parse_mode="HTML")

    @router.message(Command("fortune"))
    async def cmd_fortune(message: Message) -> None:
        if not message.from_user:
            return
        res = generate_daily_fortune(
            message.from_user.id, tz_name=stats_service.default_timezone
        )
        await message.reply(
            format_fortune_html(message.from_user.full_name, res),
            parse_mode="HTML",
        )

    @router.callback_query(F.data == "menu:version")
    async def cb_version(callback: CallbackQuery) -> None:
        if not callback.message:
            await callback.answer()
            return
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ 返回主菜单", callback_data="menu:home")]
            ]
        )
        try:
            await callback.message.edit_text(
                format_version_html(), parse_mode="HTML", reply_markup=kb
            )
        except TelegramBadRequest:
            pass
        await callback.answer()

    @router.callback_query(F.data == "menu:fortune")
    async def cb_fortune(callback: CallbackQuery) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        res = generate_daily_fortune(
            callback.from_user.id, tz_name=stats_service.default_timezone
        )
        await callback.answer("🔮 占卜完成！")
        await callback.message.answer(
            format_fortune_html(callback.from_user.full_name, res),
            parse_mode="HTML",
        )

    @router.callback_query(F.data == "menu:home")
    async def cb_menu_home(
        callback: CallbackQuery, bot: Bot, state: FSMContext
    ) -> None:
        await state.clear()
        if not callback.message:
            await callback.answer()
            return
        if callback.message.chat.type == ChatType.PRIVATE:
            kb = await build_private_home_keyboard(bot)
            text = PRIVATE_HOME_TEXT
        else:
            kb = await build_group_home_keyboard(bot, callback.message.chat.id)
            text = GROUP_HOME_TEXT
        try:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        except TelegramBadRequest:
            pass
        await callback.answer()

    @router.callback_query(F.data == "menu:quote_help")
    async def cb_quote_help(callback: CallbackQuery) -> None:
        if not callback.message:
            await callback.answer()
            return
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ 返回主菜单", callback_data="menu:home")]
            ]
        )
        try:
            await callback.message.edit_text(
                QUOTE_HELP_TEXT, parse_mode="HTML", reply_markup=kb
            )
        except TelegramBadRequest:
            pass
        await callback.answer()

    # ---------- 群内快捷面板回调 ----------
    @router.callback_query(F.data == "menu:grp_rank")
    async def cb_grp_rank(callback: CallbackQuery) -> None:
        if not callback.message:
            await callback.answer()
            return
        chat = callback.message.chat
        text = await stats_service.format_ranking_html(
            chat_id=chat.id, period="today", chat_title=chat.title or ""
        )
        await callback.answer()
        await callback.message.answer(
            text, parse_mode="HTML", reply_markup=build_rank_keyboard("today")
        )

    @router.callback_query(F.data == "menu:grp_wc")
    async def cb_grp_wc(callback: CallbackQuery) -> None:
        if not callback.message:
            await callback.answer()
            return
        chat = callback.message.chat
        freqs, top10, label = await stats_service.get_wordcloud_data(
            chat_id=chat.id, period="today"
        )
        if not freqs:
            await callback.answer(f"{label}暂无足够词频数据，先聊几句吧", show_alert=True)
            return
        await callback.answer("正在生成词云…")
        png_bytes = await render_pool.run(
            render_wordcloud_png, freqs, font_manager
        )
        caption = await stats_service.format_wordcloud_report_caption(
            chat_id=chat.id, period="today"
        )
        await callback.message.answer_photo(
            photo=BufferedInputFile(png_bytes, filename="wordcloud_today.png"),
            caption=caption,
            parse_mode="HTML",
            reply_markup=build_wc_keyboard("today"),
        )

    @router.callback_query(F.data == "menu:grp_lottery")
    async def cb_grp_lottery(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        chat = callback.message.chat
        if not await is_chat_admin(bot, chat.id, callback.from_user.id):
            await callback.answer("⛔ 仅本群管理员可发起或管理群抽奖", show_alert=True)
            return
        text, kb = await render_group_lottery_panel(bot, lottery_service, chat.id)
        await callback.answer()
        await callback.message.answer(text, parse_mode="HTML", reply_markup=kb)

    @router.callback_query(F.data == "menu:grp_sched")
    async def cb_grp_sched(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        chat = callback.message.chat
        if not await is_chat_admin(bot, chat.id, callback.from_user.id):
            await callback.answer("⛔ 仅本群管理员可设置定时播报", show_alert=True)
            return
        sched = await stats_service.repo.get_chat_schedule(
            chat.id, default_tz=stats_service.default_timezone
        )
        await callback.answer()
        await callback.message.answer(
            f"⏰ <b>词云与活跃榜定时播报设置</b>\n"
            f"当前状态：<b>{format_schedule_status(sched.schedule_type, sched.hour, sched.minute)}</b>（时区：{sched.timezone}）\n"
            f"点击下方按钮直接切换：",
            parse_mode="HTML",
            reply_markup=build_schedule_keyboard(
                sched.schedule_type, sched.hour, target_chat_id=chat.id
            ),
        )

    @router.callback_query(F.data == "menu:grp_sw")
    async def cb_grp_sw(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        chat = callback.message.chat
        if not await is_chat_admin(bot, chat.id, callback.from_user.id):
            await callback.answer("⛔ 仅本群管理员可管理停用词", show_alert=True)
            return
        words = sorted(await stats_service.repo.list_chat_stopwords(chat.id))
        await callback.answer()
        await callback.message.answer(
            f"🚫 <b>本群自定义词云停用词（共 {len(words)} 个）</b>\n"
            f"点击词条一键移除，或点击下方按钮新增：",
            parse_mode="HTML",
            reply_markup=build_stopwords_keyboard(chat.id, words),
        )

    # ---------- 私聊：我的进行中抽奖 ----------
    @router.callback_query(F.data == "menu:my_lotteries")
    async def cb_my_lotteries(callback: CallbackQuery) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        uid = callback.from_user.id
        all_active = await lottery_service.repo.list_active_lotteries()
        mine = [l for l in all_active if l.creator_id == uid]

        rows: list[list[InlineKeyboardButton]] = []
        if not mine:
            text = "📋 <b>我的进行中抽奖</b>\n\n你目前没有正在进行的抽奖，点下方按钮创建一个 👇"
            rows.append(
                [
                    InlineKeyboardButton(
                        text="🎰 发起抽奖", callback_data="menu:pm_lottery"
                    )
                ]
            )
        else:
            lines = [f"📋 <b>我的进行中抽奖（共 {len(mine)} 个）</b>\n"]
            for lot in mine[:8]:
                cnt = await lottery_service.repo.get_participant_count(lot.id)
                tag = "指定名单" if lot.roster_only else "群抽奖"
                lines.append(
                    f"• <b>#{lot.id}</b> [{tag}] {html.escape(lot.prize_title)}（{cnt} 人）"
                )
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"⚡ 立即开奖 #{lot.id}",
                            callback_data=f"lot_draw:{lot.id}",
                        ),
                        InlineKeyboardButton(
                            text=f"❌ 取消 #{lot.id}",
                            callback_data=f"lot_cancel:{lot.id}",
                        ),
                    ]
                )
            text = "\n".join(lines)
        rows.append(
            [InlineKeyboardButton(text="⬅️ 返回主菜单", callback_data="menu:home")]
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

    # ---------- 私聊：管理我的群组 ----------
    @router.callback_query(F.data == "menu:my_groups")
    async def cb_my_groups(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user:
            await callback.answer()
            return
        uid = callback.from_user.id
        known = await stats_service.repo.list_known_groups(limit=25)
        managed: list[tuple[int, str]] = []
        for cid, title in known:
            if await is_chat_admin(bot, cid, uid):
                managed.append((cid, title))

        rows: list[list[InlineKeyboardButton]] = []
        if not managed:
            text = (
                "🏘 <b>管理我的群组</b>\n\n"
                "暂未发现你担任管理员的已接入群组。\n"
                "把 Bot 拉入群组并在群里发一条消息（或点 /menu）后，群组就会出现在这里！"
            )
        else:
            text = "🏘 <b>管理我的群组</b>\n\n请选择要管理的群组 👇"
            for cid, title in managed[:15]:
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"💬 {title[:28]}",
                            callback_data=f"menu:pm_grp:{cid}",
                        )
                    ]
                )
        rows.append(
            [InlineKeyboardButton(text="⬅️ 返回主菜单", callback_data="menu:home")]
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

    @router.callback_query(F.data.startswith("menu:pm_grp:"))
    async def cb_pm_group_panel(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        target_cid = int(callback.data.split(":")[2])
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 你不是该群管理员", show_alert=True)
            return

        title = f"群组 {target_cid}"
        try:
            chat_obj = await bot.get_chat(target_cid)
            if chat_obj.title:
                title = chat_obj.title
        except Exception:
            pass

        rows: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    text="📊 发言排行", callback_data=f"menu:pm_rank:{target_cid}"
                ),
                InlineKeyboardButton(
                    text="☁️ 圆形词云", callback_data=f"menu:pm_wc:{target_cid}"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎰 常规群抽奖",
                    callback_data=f"lotw_start:{target_cid}",
                ),
                InlineKeyboardButton(
                    text="🏆 活跃榜抽奖",
                    callback_data=f"lotrk_start:{target_cid}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎯 指定名单抽奖",
                    callback_data=f"lotr_tgt:{target_cid}",
                ),
                InlineKeyboardButton(
                    text="⏰ 定时播报", callback_data=f"menu:pm_sched:{target_cid}"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🚫 词云屏蔽词", callback_data=f"menu:pm_sw:{target_cid}"
                ),
                InlineKeyboardButton(text="⬅️ 返回群组列表", callback_data="menu:my_groups"),
            ],
        ]
        try:
            await callback.message.edit_text(
                f"🏘 <b>当前群组：{html.escape(title)}</b>\n\n请选择要使用的互动与活动功能 👇",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
        except TelegramBadRequest:
            pass
        await callback.answer()

    @router.callback_query(F.data.startswith("menu:pm_rank:"))
    async def cb_pm_rank(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        target_cid = int(callback.data.split(":")[2])
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 无权查看", show_alert=True)
            return
        text = await stats_service.format_ranking_html(chat_id=target_cid, period="today")
        await callback.answer()
        await callback.message.answer(
            text,
            parse_mode="HTML",
            reply_markup=build_rank_keyboard("today", target_chat_id=target_cid),
        )

    @router.callback_query(F.data.startswith("menu:pm_wc:"))
    async def cb_pm_wc(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        target_cid = int(callback.data.split(":")[2])
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 无权查看", show_alert=True)
            return
        freqs, top10, label = await stats_service.get_wordcloud_data(
            chat_id=target_cid, period="today"
        )
        if not freqs:
            await callback.answer("该群今日暂无足够词频数据，试试切换本周/本月", show_alert=False)
            await callback.message.answer(
                f"☁️ 该群{label}暂无足够词频数据，可点击下方切换时间范围：",
                reply_markup=build_wc_keyboard("today", target_chat_id=target_cid),
            )
            return
        await callback.answer("正在生成该群词云…")
        png_bytes = await render_pool.run(
            render_wordcloud_png, freqs, font_manager
        )
        caption = await stats_service.format_wordcloud_report_caption(
            chat_id=target_cid, period="today"
        )
        await callback.message.answer_photo(
            photo=BufferedInputFile(png_bytes, filename="wordcloud_today.png"),
            caption=caption,
            parse_mode="HTML",
            reply_markup=build_wc_keyboard("today", target_chat_id=target_cid),
        )

    @router.callback_query(F.data.startswith("menu:pm_sched:"))
    async def cb_pm_sched(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        target_cid = int(callback.data.split(":")[2])
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 无权操作", show_alert=True)
            return
        sched = await stats_service.repo.get_chat_schedule(
            target_cid, default_tz=stats_service.default_timezone
        )
        await callback.answer()
        await callback.message.answer(
            f"⏰ <b>定时播报设置</b>\n当前状态：<b>{format_schedule_status(sched.schedule_type, sched.hour, sched.minute)}</b>（时区：{sched.timezone}）",
            parse_mode="HTML",
            reply_markup=build_schedule_keyboard(
                sched.schedule_type, sched.hour, target_chat_id=target_cid
            ),
        )

    @router.callback_query(F.data.startswith("menu:pm_sw:"))
    async def cb_pm_sw(callback: CallbackQuery, bot: Bot) -> None:
        if not callback.message or not callback.from_user or not callback.data:
            await callback.answer()
            return
        target_cid = int(callback.data.split(":")[2])
        if not await is_chat_admin(bot, target_cid, callback.from_user.id):
            await callback.answer("⛔ 无权操作", show_alert=True)
            return
        words = sorted(await stats_service.repo.list_chat_stopwords(target_cid))
        await callback.answer()
        await callback.message.answer(
            f"🚫 <b>群自定义词云停用词（共 {len(words)} 个）</b>\n点击词条移除，或点下方按钮新增：",
            parse_mode="HTML",
            reply_markup=build_stopwords_keyboard(target_cid, words),
        )

    return router
