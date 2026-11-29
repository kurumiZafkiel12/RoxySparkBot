from __future__ import annotations

import asyncio
import io

from PIL import Image

from bot.render.fonts import FontManager
from bot.render.pool import RenderPool
from bot.render.quote_renderer import QuoteItem, render_quote_sticker_webp
from bot.render.wordcloud_renderer import render_wordcloud_png


def test_wordcloud_render_png():
    fm = FontManager()
    freqs = {"爆裂魔法": 20, "惠惠": 15, "抽奖": 12, "贴纸": 9, "Python": 8}
    png_bytes = render_wordcloud_png(freqs, fm, title="测试群 · 今日词云")
    assert len(png_bytes) > 1000
    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.format == "PNG"
        assert img.size == (900, 540)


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
