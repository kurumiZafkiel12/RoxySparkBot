from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bot.render.fonts import FontManager

# 高质感深色 QuotLy 风格配色
BUBBLE_BG = (27, 23, 38, 248)        # #1B1726 深紫黑气泡
BUBBLE_BORDER = (58, 50, 78, 200)    # 柔和微光描边
SHADOW_COLOR = (0, 0, 0, 90)
TEXT_COLOR = (244, 246, 250, 255)
TITLE_PILL_BG = (52, 44, 72, 220)
TITLE_TEXT_COLOR = (176, 166, 204, 255)
REPLY_BG = (42, 36, 58, 230)
REPLY_TEXT_COLOR = (196, 202, 218, 255)

NAME_COLORS = [
    (255, 118, 117, 255),  # 红
    (255, 177, 66, 255),   # 橙
    (186, 156, 255, 255),  # 紫
    (105, 219, 124, 255),  # 绿
    (90, 210, 244, 255),   # 青（类似图二）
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
    author_title: str = ""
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


def _char_width(
    ch: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, emoji_size: int
) -> float:
    if _is_emoji_char(ch):
        if ord(ch) in (0x200D, 0xFE0F):
            return 0.0
        return float(emoji_size)
    try:
        return float(font.getlength(ch))
    except Exception:
        bbox = font.getbbox(ch)
        return float(bbox[2] - bbox[0]) if bbox else 24.0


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
                    ebbox = emoji_font.getbbox(ch)
                    ew = max(1, (ebbox[2] - ebbox[0]) if ebbox else target_emoji_px)
                    eh = max(1, (ebbox[3] - ebbox[1]) if ebbox else target_emoji_px)
                    pad = 12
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
                        gy = int(y + max(0, (target_emoji_px - glyph.height) // 2) + 2)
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
    # 2x 超采样遮罩保证圆形边缘丝滑无锯齿
    hi = size * 2
    mask_hi = Image.new("L", (hi, hi), 0)
    ImageDraw.Draw(mask_hi).ellipse((0, 0, hi - 1, hi - 1), fill=255)
    mask = mask_hi.resize((size, size), Image.Resampling.LANCZOS)
    mask_hi.close()

    if avatar_bytes:
        try:
            src = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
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

    bg_color = AVATAR_COLORS[abs(user_id) % len(AVATAR_COLORS)]
    avatar = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    solid = Image.new("RGBA", (size, size), bg_color)
    avatar.paste(solid, (0, 0), mask)
    solid.close()
    mask.close()

    adraw = ImageDraw.Draw(avatar)
    initial = (display_name.strip()[:1] or "?").upper()
    font = font_manager.get_bold(int(size * 0.48))
    bbox = adraw.textbbox((0, 0), initial, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (size - tw) // 2 - bbox[0]
    ty = (size - th) // 2 - bbox[1]
    adraw.text((tx, ty), initial, font=font, fill=(255, 255, 255, 255))
    return avatar


def _prepare_embedded_photo(
    photo_bytes: bytes, max_w: int, max_h: int
) -> Image.Image | None:
    try:
        img = Image.open(io.BytesIO(photo_bytes)).convert("RGBA")
        img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
        radius = 24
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


def _draw_bubble_with_tail(
    canvas: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    radius: int,
) -> None:
    """绘制带柔和阴影与 Telegram 经典左下小尾巴的圆角气泡（2x 超采样画布）。"""
    tail_w = 22
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ldraw = ImageDraw.Draw(layer)

    # 1. 气泡主体圆角矩形
    ldraw.rounded_rectangle(
        (x, y, x + w, y + h),
        radius=radius,
        fill=BUBBLE_BG,
    )
    # 2. 左下角原生风格小尾巴（无缝衔接气泡底部圆角）
    tail_poly = [
        (x - tail_w, y + h),
        (x + radius, y + h),
        (x + radius, y + h - radius),
        (x, y + h - radius),
        (x, y + h - 14),
    ]
    ldraw.polygon(tail_poly, fill=BUBBLE_BG)

    # 用平滑反弧在尾巴外侧挖出 Telegram 原生弧线
    cut = Image.new("L", canvas.size, 255)
    cdraw = ImageDraw.Draw(cut)
    cdraw.ellipse((x - tail_w * 2 - 4, y + h - 58, x, y + h - 2), fill=0)
    alpha = layer.getchannel("A")
    combined_alpha = Image.composite(alpha, Image.new("L", canvas.size, 0), cut)
    layer.putalpha(combined_alpha)
    cut.close()

    # 3. 柔和投影
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    shadow_alpha = combined_alpha.point(lambda p: min(p, SHADOW_COLOR[3]))
    shadow.paste(SHADOW_COLOR, (0, 6), shadow_alpha)
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=8))
    canvas.alpha_composite(shadow)
    shadow.close()

    # 4. 叠放气泡本体（不再画切断尾巴的边框线）
    canvas.alpha_composite(layer)
    layer.close()


def _group_consecutive(items: list[QuoteItem]) -> list[list[QuoteItem]]:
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
    """
    2x 超采样 + 紧致裁剪纯 Pillow Telegram 贴纸渲染器：
    - 彻底消除短消息右侧留白过大导致的发小发糊问题
    - 带 Telegram 经典左下小尾巴、柔和阴影、群头衔胶囊徽章与彩色 Emoji
    - 严格输出单边 512px、另一边 <= 512px、透明背景 WebP
    """
    if not items:
        raise ValueError("消息列表为空，无法生成贴纸。")

    # 全部参数按 2x 超采样高清分辨率设计
    outer_pad_x = 20
    outer_pad_y = 20
    avatar_size = 112
    avatar_gap = 26
    bubble_x = outer_pad_x + avatar_size + avatar_gap
    max_bubble_w = 820
    min_bubble_w = 340
    pad_x = 38
    pad_y = 28
    radius = 42
    max_content_w = max_bubble_w - pad_x * 2

    name_font = font_manager.get_bold(38)
    title_font = font_manager.get_regular(28)
    text_font = font_manager.get_regular(46)
    reply_name_font = font_manager.get_bold(30)
    reply_text_font = font_manager.get_regular(30)
    emoji_font = font_manager.get_emoji(50)

    line_h = 62
    name_h = 48
    reply_h = 88
    group_gap = 22
    inner_msg_gap = 18

    groups = _group_consecutive(items[:5])

    layouts = []
    max_used_bubble_w = min_bubble_w
    total_h = outer_pad_y * 2 + group_gap * max(0, len(groups) - 1)

    for grp in groups:
        first = grp[0]
        name_text = (first.display_name or f"User {first.user_id}")[:32]
        title_text = (first.author_title or "").strip()[:18]

        name_w = _measure_line_width(name_text, name_font, 38)
        title_pill_w = 0
        if title_text:
            title_pill_w = int(_measure_line_width(title_text, title_font, 28)) + 32
        header_w = name_w + (title_pill_w + 18 if title_pill_w else 0)

        content_w = min(max_content_w, header_w)
        content_h = name_h + 14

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
                rw = (
                    max(
                        _measure_line_width(reply_author_s, reply_name_font, 30),
                        _measure_line_width(reply_preview_s, reply_text_font, 30),
                    )
                    + 44
                )
                content_w = max(content_w, min(max_content_w, rw))
                content_h += reply_h + 14

            photo_img = None
            if msg.photo_bytes:
                photo_img = _prepare_embedded_photo(
                    msg.photo_bytes, max_w=max_content_w, max_h=380
                )
                if photo_img:
                    content_w = max(content_w, photo_img.width)
                    content_h += photo_img.height + 16

            wrapped_lines = _wrap_text(
                msg.text, text_font, max_content_w, emoji_size=48
            )
            for ln in wrapped_lines:
                content_w = max(content_w, _measure_line_width(ln, text_font, 48))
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

        bubble_w = int(min(max_bubble_w, max(min_bubble_w, content_w + pad_x * 2)))
        bubble_h = int(max(avatar_size + 16, content_h + pad_y * 2))
        max_used_bubble_w = max(max_used_bubble_w, bubble_w)
        layouts.append(
            {
                "first": first,
                "name_text": name_text,
                "name_w": name_w,
                "title_text": title_text,
                "title_pill_w": title_pill_w,
                "bubble_w": bubble_w,
                "bubble_h": bubble_h,
                "msgs": rendered_msgs,
            }
        )
        total_h += bubble_h

    # 紧致裁剪画布宽度：不再在右侧留大块透明空白！
    canvas_w = bubble_x + max_used_bubble_w + outer_pad_x
    canvas_h = total_h + 12  # 给底部阴影留一点余量

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    cur_y = outer_pad_y

    for lay in layouts:
        first: QuoteItem = lay["first"]
        bw: int = lay["bubble_w"]
        bh: int = lay["bubble_h"]
        name_color = NAME_COLORS[abs(first.user_id) % len(NAME_COLORS)]

        # 头像贴气泡左下对齐
        avatar_img = _make_avatar(
            first.user_id,
            first.display_name,
            first.avatar_bytes,
            avatar_size,
            font_manager,
        )
        avatar_y = cur_y + bh - avatar_size
        canvas.alpha_composite(avatar_img, (outer_pad_x, avatar_y))
        avatar_img.close()

        # 绘制带小尾巴和投影的气泡
        _draw_bubble_with_tail(canvas, bubble_x, cur_y, bw, bh, radius)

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
            target_emoji_px=38,
        )

        # 群管理员自定义头衔胶囊（如 狂三（大号））
        if lay["title_text"]:
            pill_x = int(inner_x + lay["name_w"] + 16)
            pill_w = lay["title_pill_w"]
            max_pill_right = bubble_x + bw - pad_x
            if pill_x + pill_w <= max_pill_right + 8:
                pill_y = inner_y + 4
                pill_h = 40
                draw.rounded_rectangle(
                    (pill_x, pill_y, pill_x + pill_w, pill_y + pill_h),
                    radius=16,
                    fill=TITLE_PILL_BG,
                )
                draw.text(
                    (pill_x + 16, pill_y + 3),
                    lay["title_text"],
                    font=title_font,
                    fill=TITLE_TEXT_COLOR,
                )

        inner_y += name_h + 14

        for idx, msg_lay in enumerate(lay["msgs"]):
            if idx > 0:
                inner_y += inner_msg_gap

            if msg_lay["has_reply"]:
                r_w = bw - pad_x * 2
                draw.rounded_rectangle(
                    (inner_x, inner_y, inner_x + r_w, inner_y + reply_h),
                    radius=16,
                    fill=REPLY_BG,
                )
                draw.rounded_rectangle(
                    (inner_x, inner_y, inner_x + 8, inner_y + reply_h),
                    radius=4,
                    fill=name_color,
                )
                _draw_mixed_line(
                    canvas,
                    draw,
                    (inner_x + 22, inner_y + 8),
                    msg_lay["reply_author"],
                    reply_name_font,
                    emoji_font,
                    name_color,
                    target_emoji_px=30,
                )
                r_lines = _wrap_text(
                    msg_lay["reply_text"], reply_text_font, r_w - 36, emoji_size=30
                )
                preview_line = r_lines[0] if r_lines else ""
                _draw_mixed_line(
                    canvas,
                    draw,
                    (inner_x + 22, inner_y + 46),
                    preview_line,
                    reply_text_font,
                    emoji_font,
                    REPLY_TEXT_COLOR,
                    target_emoji_px=30,
                )
                inner_y += reply_h + 14

            if msg_lay["photo"] is not None:
                p_img: Image.Image = msg_lay["photo"]
                canvas.alpha_composite(p_img, (inner_x, inner_y))
                inner_y += p_img.height + 16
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
                    target_emoji_px=48,
                )
                inner_y += line_h

        cur_y += bh + group_gap

    # 2x 超采样高精度缩放至 Telegram 静态贴纸规格（最长边精确 512px）
    scale = TARGET_STICKER_SIZE / max(canvas.width, canvas.height)
    final_w = max(1, int(round(canvas.width * scale)))
    final_h = max(1, int(round(canvas.height * scale)))
    if final_w > TARGET_STICKER_SIZE:
        final_w = TARGET_STICKER_SIZE
    if final_h > TARGET_STICKER_SIZE:
        final_h = TARGET_STICKER_SIZE
    # 确保最长边精确等于 512
    if max(final_w, final_h) != TARGET_STICKER_SIZE:
        if final_w >= final_h:
            final_w = TARGET_STICKER_SIZE
        else:
            final_h = TARGET_STICKER_SIZE

    final_img = canvas.resize((final_w, final_h), Image.Resampling.LANCZOS)
    canvas.close()

    for quality in (92, 84, 72):
        buf = io.BytesIO()
        final_img.save(buf, format="WEBP", quality=quality, method=5)
        data = buf.getvalue()
        buf.close()
        if len(data) <= 512 * 1024 or quality == 72:
            final_img.close()
            return data

    final_img.close()
    return b""
