from __future__ import annotations

import io
import random
from PIL import Image, ImageDraw
from wordcloud import WordCloud

from bot.render.fonts import FontManager

PALETTE = [
    "#FF6B6B",
    "#FFD166",
    "#06D6A0",
    "#4CC9F0",
    "#F72585",
    "#B8F2E6",
    "#FFA69E",
    "#A8DADC",
    "#F4A261",
    "#CDB4DB",
]


def _color_func(word, font_size, position, orientation, random_state=None, **kwargs):
    rng = random_state if random_state is not None else random
    return rng.choice(PALETTE)


def render_wordcloud_png(
    word_freqs: dict[str, int],
    font_manager: FontManager,
    title: str = "群高频词云",
    width: int = 900,
    height: int = 540,
) -> bytes:
    """使用轻量 wordcloud + Pillow 生成深色高对比度 PNG 词云字节流。"""
    if not word_freqs:
        raise ValueError("词频数据为空，无法生成词云。")

    header_h = 56
    cloud_h = height - header_h

    wc = WordCloud(
        font_path=font_manager.regular_path,
        width=width,
        height=cloud_h,
        background_color="#121A24",
        max_words=120,
        prefer_horizontal=0.85,
        margin=6,
        relative_scaling=0.5,
        min_font_size=16,
        max_font_size=96,
        color_func=_color_func,
        collocations=False,
        random_state=42,
    )
    wc.generate_from_frequencies(word_freqs)
    cloud_img = wc.to_image()

    canvas = Image.new("RGB", (width, height), color="#0E1621")
    draw = ImageDraw.Draw(canvas)
    title_font = font_manager.get_bold(24)
    draw.text((24, 14), title, font=title_font, fill="#E8EEF5")
    draw.line([(20, header_h - 1), (width - 20, header_h - 1)], fill="#243447", width=1)
    canvas.paste(cloud_img, (0, header_h))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    data = buf.getvalue()

    cloud_img.close()
    canvas.close()
    buf.close()
    return data
