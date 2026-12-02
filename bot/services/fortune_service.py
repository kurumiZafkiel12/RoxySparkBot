from __future__ import annotations

import hashlib
import html
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class FortuneResult:
    date_str: str
    level: str
    stars: str
    score: int
    good_items: tuple[str, str]
    bad_items: tuple[str, str]
    lucky_color: str
    lucky_number: int
    quote: str


_LEVELS: list[tuple[int, str, str]] = [
    (90, "大吉 ✨", "★★★★★"),
    (75, "中吉 🌟", "★★★★☆"),
    (60, "小吉 🍀", "★★★☆☆"),
    (45, "吉 🌤", "★★★☆☆"),
    (25, "末吉 🫧", "★★☆☆☆"),
    (0, "小凶 · 水魔法护体 🛡️", "★☆☆☆☆"),
]

_GOOD_POOL: tuple[str, ...] = (
    "群里摸鱼水群",
    "参加群抽奖",
    "早点睡觉养肝",
    "喝一杯冰美式或奶茶",
    "写代码一次通过",
    "给群友发 /q 表情包",
    "清理桌面与收藏夹",
    "听一首喜欢的歌",
    "尝试一个新灵感",
    "备份重要配置",
    "和朋友聊点轻松的话题",
    "出门散步吹吹风",
)

_BAD_POOL: tuple[str, ...] = (
    "凌晨三点硬刚 Bug",
    "不看文档直接盲敲命令",
    "冲动剁手买不需要的东西",
    "空腹喝浓咖啡",
    "在群里剧透",
    "忘记保存就关窗口",
    "和杠精浪费情绪",
    "拖延今天本来能做完的小事",
    "一边困一边刷手机",
    "直接改线上配置不备份",
)

_LUCKY_COLORS: tuple[str, ...] = (
    "洛琪希水蓝 💙",
    "星夜靛紫 💜",
    "薄荷青绿 💚",
    "暖阳琥珀 🧡",
    "樱雾浅粉 🩷",
    "月光银白 🤍",
    "澄澈天青 🩵",
    "枫叶绯红 ❤️",
)

_QUOTES: tuple[str, ...] = (
    "「水魔法讲究顺势而为，今天稳住节奏就会有好结果。」",
    "「哪怕只前进了一小步，也比停在原地更接近目标。」",
    "「灵感往往藏在轻松聊天的间隙里，别把自己绷得太紧。」",
    "「今天适合把手头最烦的小事清掉，剩下的时间交给快乐。」",
    "「好运正在路上加载中，先喝口水休息一下吧。」",
    "「遇到小插曲不用慌，冷静看一眼日志就能迎刃而解。」",
    "「保持好奇心，今天可能会遇到让你眼前一亮的新鲜事。」",
    "「认真生活的人，迟早会被温柔的小确幸砸中。」",
)


def generate_daily_fortune(
    user_id: int,
    *,
    now: datetime | None = None,
    tz_name: str = "Asia/Shanghai",
) -> FortuneResult:
    """按 user_id + 当天日期确定性生成每日一签，每人每天结果固定、零持久化开销。"""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Shanghai")
    current = now.astimezone(tz) if now else datetime.now(tz)
    date_str = current.strftime("%Y-%m-%d")

    digest = hashlib.sha256(f"roxy-fortune:{user_id}:{date_str}".encode("utf-8")).digest()

    # 幸运指数 15..100（偏向友好娱乐体验，保留少量小凶彩蛋）
    score = 15 + (int.from_bytes(digest[0:2], "big") % 86)
    level, stars = _LEVELS[-1][1], _LEVELS[-1][2]
    for threshold, lv, st in _LEVELS:
        if score >= threshold:
            level, stars = lv, st
            break

    g1 = digest[2] % len(_GOOD_POOL)
    g2 = (g1 + 1 + (digest[3] % (len(_GOOD_POOL) - 1))) % len(_GOOD_POOL)
    b1 = digest[4] % len(_BAD_POOL)
    b2 = (b1 + 1 + (digest[5] % (len(_BAD_POOL) - 1))) % len(_BAD_POOL)

    lucky_color = _LUCKY_COLORS[digest[6] % len(_LUCKY_COLORS)]
    lucky_number = (digest[7] % 99) + 1
    quote = _QUOTES[digest[8] % len(_QUOTES)]

    return FortuneResult(
        date_str=date_str,
        level=level,
        stars=stars,
        score=score,
        good_items=(_GOOD_POOL[g1], _GOOD_POOL[g2]),
        bad_items=(_BAD_POOL[b1], _BAD_POOL[b2]),
        lucky_color=lucky_color,
        lucky_number=lucky_number,
        quote=quote,
    )


def format_fortune_html(display_name: str, result: FortuneResult) -> str:
    safe_name = html.escape(display_name or "群友")
    return (
        f"🔮 <b>{safe_name} 的今日运势</b>（{result.date_str}）\n\n"
        f"✨ 运势等级：<b>{result.level}</b>\n"
        f"⭐ 幸运指数：<b>{result.score} / 100</b>  {result.stars}\n"
        f"✅ 今日宜：{result.good_items[0]}、{result.good_items[1]}\n"
        f"⚠️ 今日忌：{result.bad_items[0]}、{result.bad_items[1]}\n"
        f"🎨 幸运色：{result.lucky_color}  ·  🔢 幸运数字：<b>{result.lucky_number}</b>\n\n"
        f"💬 <i>{result.quote}</i>\n"
        f"<i>（每人每日一签，明日 00:00 自动刷新）</i>"
    )
