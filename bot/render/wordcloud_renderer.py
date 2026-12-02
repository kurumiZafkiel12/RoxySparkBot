from __future__ import annotations

import io
import random
from functools import lru_cache

import numpy as np
from PIL import Image
from wordcloud import WordCloud

from bot.render.fonts import FontManager

# 高对比度蓝绿紫黄配色（白底清晰锐利，贴合经典圆形热词云视觉）
PALETTE = [
    "#440154",
    "#482475",
    "#414487",
    "#355F8D",
    "#2A788E",
    "#21918C",
    "#22A884",
    "#44BF70",
    "#7AD151",
    "#9FD93A",
]


def _color_func(word, font_size, position, orientation, random_state=None, **kwargs):
    rng = random_state if random_state is not None else random
    return rng.choice(PALETTE)


@lru_cache(maxsize=4)
def _build_circle_mask(size: int) -> np.ndarray:
    """生成紧凑正圆蒙版：圆内 0（允许排词），圆外 255（纯白留白）。"""
    y, x = np.ogrid[:size, :size]
    center = (size - 1) / 2.0
    radius = size * 0.475
    outside = (x - center) ** 2 + (y - center) ** 2 > radius**2
    mask = np.zeros((size, size), dtype=np.uint8)
    mask[outside] = 255
    return mask


def render_wordcloud_png(
    word_freqs: dict[str, int],
    font_manager: FontManager,
    title: str = "",
    width: int = 1080,
    height: int = 1080,
) -> bytes:
    """使用轻量 wordcloud + numpy 圆形蒙版生成纯白底、高对比紧凑圆形 PNG 词云。"""
    del title  # 标题与活跃榜统一放在 Telegram 图文配文中，保持词云图本身纯粹美观
    if not word_freqs:
        raise ValueError("词频数据为空，无法生成词云。")

    size = max(512, min(width, height))
    mask = _build_circle_mask(size)

    wc = WordCloud(
        font_path=font_manager.regular_path,
        width=size,
        height=size,
        mask=mask,
        background_color="#FFFFFF",
        mode="RGB",
        max_words=180,
        prefer_horizontal=0.82,
        margin=3,
        relative_scaling=0.45,
        min_font_size=14,
        max_font_size=int(size * 0.165),
        color_func=_color_func,
        collocations=False,
        random_state=42,
    )
    wc.generate_from_frequencies(word_freqs)
    cloud_img: Image.Image = wc.to_image()

    buf = io.BytesIO()
    cloud_img.save(buf, format="PNG", optimize=True)
    data = buf.getvalue()

    cloud_img.close()
    buf.close()
    return data
