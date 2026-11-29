from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from bot.render.fonts import FontManager
from bot.render.quote_renderer import QuoteItem, render_quote_sticker_webp
from bot.render.wordcloud_renderer import render_wordcloud_png


def _make_demo_photo() -> bytes:
    img = Image.new("RGB", (320, 180), "#203347")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((16, 16, 304, 164), radius=16, fill="#2E4A66", outline="#5EB5F7", width=2)
    d.ellipse((125, 48, 195, 118), fill="#FF6B6B")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img.close()
    return buf.getvalue()


def main() -> None:
    fm = FontManager()
    print(f"[Font] regular={fm.regular_path}")
    print(f"[Font] bold={fm.bold_path}")
    print(f"[Font] emoji={fm.emoji_path}")

    # 1. 生成样张词云 sample_wordcloud.png
    sample_freqs = {
        "爆裂魔法": 48,
        "群抽奖": 36,
        "贴纸": 32,
        "惠惠": 29,
        "Python": 25,
        "词云": 24,
        "Telegram": 22,
        "红魔村": 19,
        "活跃榜": 18,
        "摸鱼": 16,
        "宵夜": 15,
        "动画": 14,
        "代码": 13,
        "服务器": 12,
        "咖啡": 11,
        "周末": 10,
        "签到": 9,
        "联机": 8,
        "音乐": 7,
        "二次元": 6,
    }
    wc_bytes = render_wordcloud_png(sample_freqs, fm, title="红魔村交流群 · 今日高频词云")
    wc_path = PROJECT_ROOT / "sample_wordcloud.png"
    wc_path.write_bytes(wc_bytes)
    with Image.open(io.BytesIO(wc_bytes)) as im:
        print(f"[WordCloud] saved={wc_path} size={im.size} mode={im.mode} bytes={len(wc_bytes)}")

    # 2. 生成样张贴纸 sample_quote.webp（多条合并 + 同人合并 + Reply + 附图 + Emoji）
    quote_items = [
        QuoteItem(
            user_id=10001,
            display_name="惠惠 Megumin",
            text="今天的群抽奖终于要开奖啦！🔥✨",
            reply_author="佐藤和真",
            reply_text="提醒一下大家，近 7 天发言满 5 条才能参与哦",
        ),
        QuoteItem(
            user_id=10001,
            display_name="惠惠 Megumin",
            text="Explosion！！中奖的欧皇记得出来请客 🎁🎉",
            photo_bytes=_make_demo_photo(),
        ),
        QuoteItem(
            user_id=20002,
            display_name="佐藤和真",
            text="这气泡贴纸居然纯 Pillow 渲染出来的，内存还这么省 😂",
        ),
    ]
    webp_bytes = render_quote_sticker_webp(quote_items, fm)
    webp_path = PROJECT_ROOT / "sample_quote.webp"
    webp_path.write_bytes(webp_bytes)
    with Image.open(io.BytesIO(webp_bytes)) as im:
        print(f"[Quote] saved={webp_path} size={im.size} mode={im.mode} bytes={len(webp_bytes)}")


if __name__ == "__main__":
    main()
