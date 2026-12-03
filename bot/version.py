from __future__ import annotations

__version__ = "0.0.4"

RELEASE_NOTES: list[tuple[str, str, list[str]]] = [
    (
        "0.0.4",
        "2026-12-03",
        [
            "新增「🎮 漫游速报与定时推送」（/acg 及主菜单按钮）：支持每日新番（Bangumi）、热门漫画、Steam 中文特惠与 Epic 喜加一",
            "支持群组与私聊按分类自由勾选（动漫/漫画/游戏）及多档定时推送（每 6/12 小时、每日 09/12/18/21:00），重启自动恢复",
            "内置 15 分钟内存缓存、单源超时容错隔离与 SQLite 4MB 低内存页缓存优化",
        ],
    ),
    (
        "0.0.3",
        "2026-12-03",
        [
            "合并「词云」与「发言排行榜」为统一单条图文卡片，支持 今日/本周/本月/总榜 4 档切换（/rank 自动兼容）",
            "恢复拉群链接的管理员权限勾选，确保正常读取群聊统计词云与显示群头衔（不做群管）",
            "进一步精简群组 / 命令列表与主面板，消除重复入口",
        ],
    ),
    (
        "0.0.2",
        "2026-12-03",
        [
            "新增「🏆 活跃榜抽奖」：支持按今日/本周/本月活跃榜前 N 名自动生成抽奖名单",
            "词云与活跃榜文案改为 RoxySparkBot 原创风格，明确周榜每周一重算、月榜每月 1 日重算",
        ],
    ),
]


def format_version_html() -> str:
    """格式化当前版本与近期更新日志（HTML）。"""
    lines = [f"✨ <b>RoxySparkBot v{__version__}</b>", ""]
    for ver, date_str, items in RELEASE_NOTES[:3]:
        lines.append(f"📦 <b>v{ver}</b>（{date_str}）")
        for item in items:
            lines.append(f"  • {item}")
        lines.append("")
    lines.append("💡 <i>版本规则：从 0.0.1 起步，每次 +0.0.1、满 10 进一；升级后发 /version 即可核对。</i>")
    return "\n".join(lines).strip()
