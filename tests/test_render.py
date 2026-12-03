from __future__ import annotations

import asyncio
import io

from PIL import Image

from bot.handlers.quote import _parse_quote_args
from bot.render.fonts import FontManager
from bot.render.pool import RenderPool
from bot.render.quote_renderer import QuoteItem, render_quote_sticker_webp
from bot.render.wordcloud_renderer import render_wordcloud_png
from bot.services.quote_buffer import BufferedMessage, QuoteMessageBuffer


def test_quote_sequence_stays_within_topic_and_uses_message_order():
    buffer = QuoteMessageBuffer()
    buffer.push(-100, BufferedMessage(11, 1, "群友", "起点", message_thread_id=1))
    buffer.push(-100, BufferedMessage(14, 1, "群友", "第三条", message_thread_id=1))
    buffer.push(-100, BufferedMessage(12, 2, "群友", "其他话题", message_thread_id=2))
    buffer.push(-100, BufferedMessage(13, 1, "群友", "第二条", message_thread_id=1))

    messages = buffer.get_sequence(-100, 11, 3, thread_id=1)
    assert [message.message_id for message in messages] == [11, 13, 14]


def test_wordcloud_render_png():
    fm = FontManager()
    freqs = {"爆裂魔法": 20, "惠惠": 15, "抽奖": 12, "贴纸": 9, "Python": 8}
    png_bytes = render_wordcloud_png(freqs, fm, title="测试群 · 今日词云")
    assert len(png_bytes) > 1000
    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.format == "PNG"
        assert img.size == (1080, 1080)
        # 圆形蒙版四角应保持纯白背景
        assert img.getpixel((0, 0)) == (255, 255, 255)
        assert img.getpixel((1079, 1079)) == (255, 255, 255)


def test_quote_render_single_and_multi_webp():
    fm = FontManager()

    # 1. 单条带 Reply 预览
    single_bytes = render_quote_sticker_webp(
        [
            QuoteItem(
                user_id=101,
                display_name="惠惠",
                text="爆裂魔法天下第一！🔥✨",
                reply_author="和真",
                reply_text="不要在城里放魔法啊喂",
            )
        ],
        fm,
    )
    assert 500 < len(single_bytes) <= 512 * 1024
    with Image.open(io.BytesIO(single_bytes)) as img:
        assert img.format == "WEBP"
        assert img.mode == "RGBA"
        w, h = img.size
        assert max(w, h) == 512
        assert w <= 512 and h <= 512
        # 四角应为透明背景
        assert img.getpixel((0, 0))[3] == 0

    # 2. 多条合并（同人连续合并 + 换人分头像 + 附图）
    demo_photo = Image.new("RGB", (200, 120), "#335577")
    pbuf = io.BytesIO()
    demo_photo.save(pbuf, format="PNG")
    demo_photo.close()

    multi_bytes = render_quote_sticker_webp(
        [
            QuoteItem(user_id=101, display_name="惠惠", text="第一句连续发言"),
            QuoteItem(
                user_id=101,
                display_name="惠惠",
                text="第二句连续发言带图",
                photo_bytes=pbuf.getvalue(),
            ),
            QuoteItem(user_id=202, display_name="和真", text="换人回复一句测试自动换行" * 4),
        ],
        fm,
    )
    assert 500 < len(multi_bytes) <= 512 * 1024
    with Image.open(io.BytesIO(multi_bytes)) as img:
        assert img.format == "WEBP"
        assert img.mode == "RGBA"
        w, h = img.size
        assert max(w, h) == 512
        assert w <= 512 and h <= 512


async def test_render_pool_concurrency():
    pool = RenderPool(concurrency=2)
    try:
        results = await asyncio.gather(
            pool.run(lambda x: x * 2, 10),
            pool.run(lambda x: x * 2, 20),
            pool.run(lambda x: x * 2, 30),
        )
        assert results == [20, 40, 60]
    finally:
        pool.shutdown()


def test_quote_buffer_and_arg_parsing():
    assert _parse_quote_args("/q") == (1, False)
    assert _parse_quote_args("/q 3") == (3, False)
    assert _parse_quote_args("/q r") == (1, True)
    assert _parse_quote_args("/q 4 r") == (4, True)
    assert _parse_quote_args("/q 99") == (5, False)

    buf = QuoteMessageBuffer(max_chats=2, maxlen_per_chat=4)
    for mid in range(1, 6):
        buf.push(-100, BufferedMessage(mid, 10, "惠惠", f"msg-{mid}"))

    # 环形容量 4，msg-1 已被淘汰，剩下 2,3,4,5
    assert buf.get_sequence(-100, 1, 2) is None
    seq = buf.get_sequence(-100, 3, 5)
    assert seq is not None
    assert [m.message_id for m in seq] == [3, 4, 5]

    # LRU 群数量上限 2
    buf.push(-200, BufferedMessage(1, 11, "和真", "a"))
    buf.push(-300, BufferedMessage(1, 12, "阿库娅", "b"))
    assert buf.get_sequence(-100, 3, 1) is None
