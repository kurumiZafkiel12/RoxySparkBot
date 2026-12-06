from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.enums import ChatType

from bot.db import StatsRepo
from bot.handlers.userinfo import create_userinfo_router, format_user_info_html


def test_format_user_info_html_full_and_minimal():
    full = format_user_info_html(
        user_id=8842059740,
        first_name="くるみ",
        last_name="ときさき",
        username="KurumiTokisaki12666",
        language_code="zh-hans",
        custom_title="狂三（大号）",
        chat_id=-100123456,
    )
    assert full.startswith("@KurumiTokisaki12666\n")
    assert "用户 ID：<code>8842059740</code>" in full
    assert "名字：くるみ" in full
    assert "姓氏：ときさき" in full
    assert "语言：zh-hans" in full
    assert "群头衔：狂三（大号）" in full
    assert "当前群组 ID：<code>-100123456</code>" in full

    minimal = format_user_info_html(user_id=123456, first_name="洛琪希")
    assert "用户名：未设置" in minimal
    assert "姓氏：" not in minimal
    assert "语言：" not in minimal
    assert "当前群组 ID：" not in minimal


async def test_userinfo_handler_self_reply_and_username(stats_repo: StatsRepo):
    await stats_repo.record_message(
        chat_id=-10088,
        user_id=8842059740,
        display_name="くるみ ときさき",
        username="KurumiTokisaki12666",
        stat_date="2026-12-06",
        words=["测试"],
    )

    router = create_userinfo_router(stats_repo)
    cmd_handler = router.message.handlers[0].callback

    bot = SimpleNamespace(
        get_chat_member=AsyncMock(
            return_value=SimpleNamespace(
                user=SimpleNamespace(
                    id=8842059740,
                    first_name="くるみ",
                    last_name="ときさき",
                    username="KurumiTokisaki12666",
                    language_code="zh-hans",
                    is_bot=False,
                ),
                custom_title="狂三（大号）",
            )
        ),
        get_chat=AsyncMock(),
    )

    # 1. 裸 /id 查自己
    reply_mock = AsyncMock()
    msg_self = SimpleNamespace(
        text="/id",
        chat=SimpleNamespace(id=-10088, type=ChatType.SUPERGROUP),
        from_user=SimpleNamespace(
            id=8842059740,
            first_name="くるみ",
            last_name="ときさき",
            username="KurumiTokisaki12666",
            language_code="zh-hans",
            is_bot=False,
        ),
        reply_to_message=None,
        reply=reply_mock,
    )
    await cmd_handler(msg_self, bot)
    sent_text = reply_mock.await_args.args[0]
    assert "@KurumiTokisaki12666" in sent_text
    assert "用户 ID：<code>8842059740</code>" in sent_text
    assert "当前群组 ID：<code>-10088</code>" in sent_text

    # 2. /info @KurumiTokisaki12666 通过数据库反查用户名
    reply_mock.reset_mock()
    msg_at = SimpleNamespace(
        text="/info @KurumiTokisaki12666",
        chat=SimpleNamespace(id=-10088, type=ChatType.SUPERGROUP),
        from_user=SimpleNamespace(id=1, first_name="群友", last_name=None, username=None, language_code=None, is_bot=False),
        reply_to_message=None,
        reply=reply_mock,
    )
    await cmd_handler(msg_at, bot)
    sent_at = reply_mock.await_args.args[0]
    assert "用户 ID：<code>8842059740</code>" in sent_at
    assert "名字：くるみ" in sent_at
    assert "姓氏：ときさき" in sent_at

    # 3. 回复隐藏转发来源消息
    reply_mock.reset_mock()
    msg_hidden = SimpleNamespace(
        text="/id",
        chat=SimpleNamespace(id=-10088, type=ChatType.SUPERGROUP),
        from_user=SimpleNamespace(id=1, first_name="群友", last_name=None, username=None, language_code=None, is_bot=False),
        reply_to_message=SimpleNamespace(
            forward_origin=SimpleNamespace(sender_user=None, sender_user_name="神秘人"),
            from_user=None,
            sender_chat=None,
        ),
        reply=reply_mock,
    )
    await cmd_handler(msg_hidden, bot)
    assert "转发隐私保护" in reply_mock.await_args.args[0]
