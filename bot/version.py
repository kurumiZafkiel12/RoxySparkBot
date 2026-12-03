from __future__ import annotations

import logging
import re
import time

import aiohttp

logger = logging.getLogger(__name__)

__version__ = "0.1.0"

_REMOTE_VERSION_URL = (
    "https://raw.githubusercontent.com/kurumiZafkiel12/RoxySparkBot/main/bot/version.py"
)
_VERSION_RE = re.compile(r'__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']')
_CACHE_TTL_SEC = 300
_remote_cache: tuple[float, str | None] | None = None

RELEASE_NOTES: list[tuple[str, str, list[str]]] = [
    (
        "0.1.0",
        "2026-12-04",
        [
            "修复抽奖报名与开奖的并发问题，中奖名单与开奖状态一起提交，长名单分页并按配置时区显示开奖时间",
            "升级备份按实际 DB_PATH 生成包含 WAL 数据的快照，定时词云在无词频时发送文字活跃榜",
            "修复长停用词删除、跨话题贴纸引用、ACG 订阅与漫画榜，以及无效时区导致的启动问题",
        ],
    ),
    (
        "0.0.9",
        "2026-12-03",
        [
            "修复文件、音频、圆形视频、投票等群消息遗漏，并统计被向导处理的普通回复",
            "按 Telegram 的消息发送时间归档活跃度，修复延迟投递跨午夜时归错日期",
        ],
    ),
    (
        "0.0.8",
        "2026-12-03",
        [
            "新增 /check 群权限与隐私模式自检指令，并在无权限+未关隐私模式的群内自动提示原因",
            "补齐 BotCommandScopeDefault 默认指令注册，提升多客户端与群组裸指令兼容性",
        ],
    ),
    (
        "0.0.7",
        "2026-12-03",
        [
            "重构 /q 头像获取与缓存逻辑：优先读取 get_chat 最新主头像并按 file_unique_id 缓存，用户换头像立即同步刷新",
            "完善群活跃榜统计覆盖：短回复、图片、贴纸、动图等普通发言均计入活跃榜",
        ],
    ),
    (
        "0.0.6",
        "2026-12-03",
        [
            "新增在线版本检测与「📜 更新日志（创建者）」专属权限（需配置 .env 的 BOT_OWNER_IDS）",
        ],
    ),
]


def parse_version_tuple(version_str: str) -> tuple[int, int, int]:
    parts = version_str.strip().lstrip("vV").split(".")
    if len(parts) != 3:
        return (0, 0, 0)
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return (0, 0, 0)


def extract_version_from_source(source: str) -> str | None:
    m = _VERSION_RE.search(source)
    return m.group(1) if m else None


async def fetch_remote_latest_version() -> str | None:
    """从 GitHub main 分支检测最新版本号（带 5 分钟缓存，失败静默返回 None）。"""
    global _remote_cache
    now = time.monotonic()
    if _remote_cache is not None and now - _remote_cache[0] <= _CACHE_TTL_SEC:
        return _remote_cache[1]
    try:
        timeout = aiohttp.ClientTimeout(total=5, connect=3)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(_REMOTE_VERSION_URL) as resp:
                if resp.status == 200:
                    ver = extract_version_from_source(await resp.text())
                    _remote_cache = (now, ver)
                    return ver
    except Exception as exc:
        logger.debug("检测 GitHub 最新版本失败（忽略）: %s", exc)
    return None


def format_version_html(remote_version: str | None = None) -> str:
    """格式化当前版本、远端更新检测状态与近期更新日志（HTML）。"""
    lines = [f"✨ <b>RoxySparkBot v{__version__}</b>"]
    if remote_version:
        if parse_version_tuple(remote_version) > parse_version_tuple(__version__):
            lines.append(
                f"🆕 检测到新版本 <b>v{remote_version}</b>，VPS 执行 "
                "<code>cd /root/RoxySparkBot && bash scripts/upgrade.sh</code> 即可升级"
            )
        else:
            lines.append(f"✅ 当前已是最新版本（GitHub main: v{remote_version}）")
    lines.append("")
    for ver, date_str, items in RELEASE_NOTES[:3]:
        lines.append(f"📦 <b>v{ver}</b>（{date_str}）")
        for item in items:
            lines.append(f"  • {item}")
        lines.append("")
    lines.append("💡 <i>版本规则：从 0.0.1 起步，每次 +0.0.1、满 10 进一。</i>")
    return "\n".join(lines).strip()


async def format_version_with_check_html() -> str:
    remote_ver = await fetch_remote_latest_version()
    return format_version_html(remote_version=remote_ver)
