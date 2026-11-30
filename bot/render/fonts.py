from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from bot.config import PROJECT_ROOT

REGULAR_FONT_CANDIDATES = [
    # 项目内可选字体
    str(PROJECT_ROOT / "assets" / "fonts" / "NotoSansSC-Regular.ttf"),
    str(PROJECT_ROOT / "assets" / "fonts" / "wqy-microhei.ttc"),
    # Linux (Docker / Debian / Ubuntu) — 优先思源黑体 Noto Sans CJK
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    # Windows
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\arial.ttf",
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
]

BOLD_FONT_CANDIDATES = [
    str(PROJECT_ROOT / "assets" / "fonts" / "NotoSansSC-Bold.ttf"),
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
]

EMOJI_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    r"C:\Windows\Fonts\seguiemj.ttf",
    "/System/Library/Fonts/Apple Color Emoji.ttc",
]


def _pick_first_existing(preferred: str, candidates: list[str]) -> str | None:
    if preferred and Path(preferred).is_file():
        return preferred
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


class FontManager:
    """跨平台中文字体与 Emoji 字体探测及小容量 LRU 缓存。"""

    def __init__(
        self,
        font_path: str = "",
        bold_font_path: str = "",
        emoji_font_path: str = "",
    ) -> None:
        self.regular_path = _pick_first_existing(font_path, REGULAR_FONT_CANDIDATES)
        self.bold_path = (
            _pick_first_existing(bold_font_path, BOLD_FONT_CANDIDATES)
            or self.regular_path
        )
        self.emoji_path = _pick_first_existing(emoji_font_path, EMOJI_FONT_CANDIDATES)

    @staticmethod
    @lru_cache(maxsize=24)
    def _load_truetype(path: str, size: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(path, size=size)

    def get_regular(self, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        if self.regular_path:
            return self._load_truetype(self.regular_path, size)
        return ImageFont.load_default()

    def get_bold(self, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        if self.bold_path:
            return self._load_truetype(self.bold_path, size)
        return self.get_regular(size)

    def get_emoji(self, size: int) -> ImageFont.FreeTypeFont | None:
        if not self.emoji_path:
            return None
        try:
            return self._load_truetype(self.emoji_path, size)
        except OSError:
            # 部分位图彩色字体（如 NotoColorEmoji）仅支持固定像素尺寸（如 109）
            for fixed in (109, 64, 32):
                try:
                    return self._load_truetype(self.emoji_path, fixed)
                except OSError:
                    continue
            return None
