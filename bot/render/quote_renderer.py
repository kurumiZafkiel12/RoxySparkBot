from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

from bot.render.fonts import FontManager

# Telegram 深色主题配色
BUBBLE_BG = (24, 37, 51, 255)  # #182533
BUBBLE_BORDER = (38, 56, 74, 255)
TEXT_COLOR = (238, 243, 248, 255)
REPLY_BG = (31, 48, 66, 255)
REPLY_TEXT_COLOR = (176, 194, 212, 255)

NAME_COLORS = [
    (255, 118, 117, 255),  # 红
    (255, 177, 66, 255),   # 橙
    (177, 151, 252, 255),  # 紫
    (105, 219, 124, 255),  # 绿
    (102, 217, 232, 255),  # 青
    (116, 192, 252, 255),  # 蓝
    (247, 131, 172, 255),  # 粉
]

AVATAR_COLORS = [
    (225, 112, 118, 255),
    (238, 162, 74, 255),
    (149, 117, 205, 255),
    (102, 187, 106, 255),
    (77, 182, 172, 255),
    (92, 156, 230, 255),
    (236, 112, 160, 255),
]

MAX_TEXT_CHARS = 500
MAX_REPLY_CHARS = 70
TARGET_STICKER_SIZE = 512


@dataclass(frozen=True)
class QuoteItem:
    user_id: int
    display_name: str
    text: str
    avatar_bytes: bytes | None = None
    reply_author: str = ""
    reply_text: str = ""
    photo_bytes: bytes | None = None


def _is_emoji_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x1F300 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2300 <= cp <= 0x23FF
        or cp in (0x200D, 0xFE0F)
    )


def _split_runs(text: str) -> list[tuple[str, bool]]:
    """将一行文本切分为 (片段, 是否为Emoji) 序列，便于独立使用 Emoji 字体渲染。"""
    if not text:
        return []
    runs: list[tuple[str, bool]] = []
    buf: list[str] = []
    cur_emoji = _is_emoji_char(text[0])
    for ch in text:
        flag = _is_emoji_char(ch)
        if flag == cur_emoji:
            buf.append(ch)
        else:
            runs.append(("".join(buf), cur_emoji))
            buf = [ch]
            cur_emoji = flag
    if buf:
        runs.append(("".join(buf), cur_emoji))
    return runs


def _char_width(ch: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, emoji_size: int) -> float:
    if _is_emoji_char(ch):
        if ord(ch) in (0x200D, 0xFE0F):
            return 0.0
        return float(emoji_size)
    try:
        return float(font.getlength(ch))
    except Exception:
        bbox = font.getbbox(ch)
        return float(bbox[2] - bbox[0]) if bbox else 12.0


def _wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    emoji_size: int,
) -> list[str]:
    if not text:
        return []
    text = text[:MAX_TEXT_CHARS] + ("…" if len(text) > MAX_TEXT_CHARS else "")
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        cur = ""
        cur_w = 0.0
        for ch in paragraph:
            w = _char_width(ch, font, emoji_size)
            if cur and cur_w + w > max_width:
                lines.append(cur)
                cur = ch
                cur_w = w
            else:
                cur += ch
                cur_w += w
        if cur:
            lines.append(cur)
    return lines


def _measure_line_width(
    line: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    emoji_size: int,
) -> float:
    return sum(_char_width(ch, font, emoji_size) for ch in line)


def _draw_mixed_line(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    line: str,
    text_font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    emoji_font: ImageFont.FreeTypeFont | None,
    fill: tuple[int, int, int, int],
    target_emoji_px: int,
) -> None:
    x, y = float(xy[0]), float(xy[1])
    for segment, is_emoji in _split_runs(line):
        if not segment:
            continue
        if is_emoji and emoji_font is not None:
            for ch in segment:
                if ord(ch) in (0x200D, 0xFE0F):
                    continue
                try:
                    # 独立小画布渲染彩色 Emoji 后等比缩放，兼容位图彩色字体（NotoColorEmoji）
                    ebbox = emoji_font.getbbox(ch)
                    ew = max(1, (ebbox[2] - ebbox[0]) if ebbox else target_emoji_px)
                    eh = max(1, (ebbox[3] - ebbox[1]) if ebbox else target_emoji_px)
                    pad = 8
                    tmp = Image.new("RGBA", (ew + pad * 2, eh + pad * 2), (0, 0, 0, 0))
                    tdraw = ImageDraw.Draw(tmp)
                    ox = pad - (ebbox[0] if ebbox else 0)
                    oy = pad - (ebbox[1] if ebbox else 0)
                    try:
                        tdraw.text((ox, oy), ch, font=emoji_font, embedded_color=True)
                    except TypeError:
                        tdraw.text((ox, oy), ch, font=emoji_font, fill=fill)
                    cropped = tmp.getbbox()
                    if cropped:
                        glyph = tmp.crop(cropped)
                        glyph.thumbnail(
                            (target_emoji_px, target_emoji_px),
                            Image.Resampling.LANCZOS,
                        )
                        gy = int(y + max(0, (target_emoji_px - glyph.height) // 2))
                        canvas.alpha_composite(glyph, (int(x), gy))
                        glyph.close()
                    tmp.close()
                except Exception:
                    draw.text((int(x), int(y)), ch, font=text_font, fill=fill)
                x += target_emoji_px
        else:
            draw.text((int(x), int(y)), segment, font=text_font, fill=fill)
            x += _measure_line_width(segment, text_font, target_emoji_px)


def _make_avatar(
    user_id: int,
    display_name: str,
    avatar_bytes: bytes | None,
    size: int,
    font_manager: FontManager,
) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse((0, 0, size - 1, size - 1), fill=255)

    if avatar_bytes:
        try:
            src = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            # 居中裁剪正方形
            side = min(src.width, src.height)
            left = (src.width - side) // 2
            top = (src.height - side) // 2
            cropped = src.crop((left, top, left + side, top + side))
            resized = cropped.resize((size, size), Image.Resampling.LANCZOS)
            out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            out.paste(resized, (0, 0), mask)
            src.close()
            cropped.close()
            resized.close()
            mask.close()
            return out
        except Exception:
            pass

    # 无头像时按 Telegram 规则生成彩色首字母头像
    bg_color = AVATAR_COLORS[abs(user_id) % len(AVATAR_COLORS)]
    avatar = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    adraw = ImageDraw.Draw(avatar)
    adraw.ellipse((0, 0, size - 1, size - 1), fill=bg_color)

    initial = (display_name.strip()[:1] or "?").upper()
    font = font_manager.get_bold(int(size * 0.48))
    bbox = adraw.textbbox((0, 0), initial, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (size - tw) // 2 - bbox[0]
    ty = (size - th) // 2 - bbox[1]
    adraw.text((tx, ty), initial, font=font, fill=(255, 255, 255, 255))
    mask.close()
    return avatar


def _prepare_embedded_photo(photo_bytes: bytes, max_w: int, max_h: int) -> Image.Image | None:
    try:
        img = Image.open(io.BytesIO(photo_bytes)).convert("RGBA")
        img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
        # 圆角裁剪
        radius = 12
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, img.width - 1, img.height - 1), radius=radius, fill=255
        )
        rounded = Image.new("RGBA", img.size, (0, 0, 0, 0))
        rounded.paste(img, (0, 0), mask)
        img.close()
        mask.close()
        return rounded
    except Exception:
        return None


def _group_consecutive(items: list[QuoteItem]) -> list[list[QuoteItem]]:
    """同一用户连续发言自动合并到同一气泡组，不同用户分开显示头像。"""
    groups: list[list[QuoteItem]] = []
    for item in items:
        if groups and groups[-1][0].user_id == item.user_id:
            groups[-1].append(item)
        else:
            groups.append([item])
    return groups


def render_quote_sticker_webp(
    items: list[QuoteItem],
    font_manager: FontManager,
) -> bytes:
    """使用纯 Pillow 渲染深色 Telegram 气泡贴纸，输出 512px 透明背景 WebP。"""
    if not items:
        raise ValueError("消息列表为空，无法生成贴纸。")

    # 基础排版尺寸（按 512px 宽设计，高清清晰且零冗余缩放）
    canvas_w = TARGET_STICKER_SIZE
    outer_pad = 12
    avatar_size = 54
    avatar_gap = 12
    bubble_x = outer_pad + avatar_size + avatar_gap
    max_bubble_w = canvas_w - bubble_x - outer_pad
    pad_x = 16
    pad_y = 14
    max_content_w = max_bubble_w - pad_x * 2

    name_font = font_manager.get_bold(19)
    text_font = font_manager.get_regular(20)
    reply_name_font = font_manager.get_bold(15)
    reply_text_font = font_manager.get_regular(15)
    emoji_font = font_manager.get_emoji(22)

    line_h = 28
    name_h = 25
    reply_h = 44
    group_gap = 10
    inner_msg_gap = 10

    groups = _group_consecutive(items[:5])

    # 第一遍：预先计算每个气泡组的内容布局与高度
    layouts = []
    total_h = outer_pad * 2 + group_gap * max(0, len(groups) - 1)

    for grp in groups:
        first = grp[0]
        name_text = (first.display_name or f"User {first.user_id}")[:32]
        content_w = _measure_line_width(name_text, name_font, 19)
        content_h = name_h + 6

        rendered_msgs = []
        for idx, msg in enumerate(grp):
            if idx > 0:
                content_h += inner_msg_gap

            has_reply = bool(msg.reply_author or msg.reply_text)
            reply_author_s = (msg.reply_author or "引用消息")[:28]
            reply_preview_s = (msg.reply_text or "").replace("\n", " ")
            if len(reply_preview_s) > MAX_REPLY_CHARS:
                reply_preview_s = reply_preview_s[:MAX_REPLY_CHARS] + "…"
            if has_reply:
                rw = max(
                    _measure_line_width(reply_author_s, reply_name_font, 15),
                    _measure_line_width(reply_preview_s, reply_text_font, 15),
                ) + 22
                content_w = max(content_w, min(max_content_w, rw))
                content_h += reply_h + 6

            photo_img = None
            if msg.photo_bytes:
                photo_img = _prepare_embedded_photo(
                    msg.photo_bytes, max_w=max_content_w, max_h=200
                )
                if photo_img:
                    content_w = max(content_w, photo_img.width)
                    content_h += photo_img.height + 8

            wrapped_lines = _wrap_text(msg.text, text_font, max_content_w, emoji_size=21)
            for ln in wrapped_lines:
                content_w = max(content_w, _measure_line_width(ln, text_font, 21))
            if wrapped_lines:
                content_h += len(wrapped_lines) * line_h

            rendered_msgs.append(
                {
                    "has_reply": has_reply,
                    "reply_author": reply_author_s,
                    "reply_text": reply_preview_s,
                    "photo": photo_img,
                    "lines": wrapped_lines,
                }
            )

        bubble_w = int(min(max_bubble_w, max(140, content_w + pad_x * 2)))
        bubble_h = int(max(avatar_size, content_h + pad_y * 2))
        layouts.append(
            {
                "first": first,
                "name_text": name_text,
                "bubble_w": bubble_w,
                "bubble_h": bubble_h,
                "msgs": rendered_msgs,
            }
        )
        total_h += bubble_h

    # 第二遍：透明 RGBA 画布绘制
    canvas = Image.new("RGBA", (canvas_w, total_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    cur_y = outer_pad

    for lay in layouts:
        first: QuoteItem = lay["first"]
        bw: int = lay["bubble_w"]
        bh: int = lay["bubble_h"]
        name_color = NAME_COLORS[abs(first.user_id) % len(NAME_COLORS)]

        # 头像贴在气泡左下对齐（更符合 Telegram 视觉习惯）
        avatar_img = _make_avatar(
            first.user_id, first.display_name, first.avatar_bytes, avatar_size, font_manager
        )
        avatar_y = cur_y + bh - avatar_size
        canvas.alpha_composite(avatar_img, (outer_pad, avatar_y))
        avatar_img.close()

        # 绘制圆角气泡
        draw.rounded_rectangle(
            (bubble_x, cur_y, bubble_x + bw, cur_y + bh),
            radius=18,
            fill=BUBBLE_BG,
            outline=BUBBLE_BORDER,
            width=1,
        )

        inner_x = bubble_x + pad_x
        inner_y = cur_y + pad_y

        # 昵称
        _draw_mixed_line(
            canvas,
            draw,
            (inner_x, inner_y),
            lay["name_text"],
            name_font,
            emoji_font,
            name_color,
            target_emoji_px=19,
        )
        inner_y += name_h + 6

        for idx, msg_lay in enumerate(lay["msgs"]):
            if idx > 0:
                inner_y += inner_msg_gap

            if msg_lay["has_reply"]:
                r_w = bw - pad_x * 2
                draw.rounded_rectangle(
                    (inner_x, inner_y, inner_x + r_w, inner_y + reply_h),
                    radius=8,
                    fill=REPLY_BG,
                )
                draw.rounded_rectangle(
                    (inner_x, inner_y, inner_x + 4, inner_y + reply_h),
                    radius=2,
                    fill=name_color,
                )
                _draw_mixed_line(
                    canvas,
                    draw,
                    (inner_x + 12, inner_y + 4),
                    msg_lay["reply_author"],
                    reply_name_font,
                    emoji_font,
                    name_color,
                    target_emoji_px=15,
                )
                # 裁剪超出宽度的回复预览
                r_lines = _wrap_text(
                    msg_lay["reply_text"], reply_text_font, r_w - 20, emoji_size=15
                )
                preview_line = r_lines[0] if r_lines else ""
                _draw_mixed_line(
                    canvas,
                    draw,
                    (inner_x + 12, inner_y + 23),
                    preview_line,
                    reply_text_font,
                    emoji_font,
                    REPLY_TEXT_COLOR,
                    target_emoji_px=15,
                )
                inner_y += reply_h + 6

            if msg_lay["photo"] is not None:
                p_img: Image.Image = msg_lay["photo"]
                canvas.alpha_composite(p_img, (inner_x, inner_y))
                inner_y += p_img.height + 8
                p_img.close()

            for ln in msg_lay["lines"]:
                _draw_mixed_line(
                    canvas,
                    draw,
                    (inner_x, inner_y),
                    ln,
                    text_font,
                    emoji_font,
                    TEXT_COLOR,
                    target_emoji_px=21,
                )
                inner_y += line_h

        cur_y += bh + group_gap

    # 严格遵守 Telegram 静态贴纸规格：单边 512px，另一边 <= 512px
    if canvas.height > TARGET_STICKER_SIZE:
        scale = TARGET_STICKER_SIZE / canvas.height
        new_w = max(1, int(round(canvas.width * scale)))
        resized = canvas.resize((new_w, TARGET_STICKER_SIZE), Image.Resampling.LANCZOS)
        canvas.close()
        canvas = resized

    # 导出透明背景 WebP（控制体积 <= 512KB）
    for quality in (90, 80, 68):
        buf = io.BytesIO()
        canvas.save(buf, format="WEBP", quality=quality, method=4)
        data = buf.getvalue()
        buf.close()
        if len(data) <= 512 * 1024 or quality == 68:
            canvas.close()
            return data

    canvas.close()
    return b""
