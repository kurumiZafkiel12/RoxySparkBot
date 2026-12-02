from __future__ import annotations

__version__ = "0.0.3"

RELEASE_NOTES: list[tuple[str, str, list[str]]] = [
    (
        "0.0.3",
        "2026-12-03",
        [
            "合并「词云」与「发言排行榜」为统一单条图文卡片，支持 今日/本周/本月/总榜 4 档切换（/rank 自动兼容）",
            "恢复拉群链接的管理员权限勾选，确保正常读取群聊统计词云与显示群头衔（不做群管）",
            "进一步精简群组 / 命令列表与群主面板（3 行 6 按钮），彻底消除重复入口",
        ],
    ),
    (
        "0.0.2",
        "2026-12-03",
        [
            "新增「🏆 活跃榜抽奖」：支持按今日/本周/本月活跃榜前 N 名自动生成抽奖名单",
            "词云与活跃榜文案改为 RoxySparkBot 原创风格，明确周榜每周一重算、月榜每月 1 日重算",
            "按使用频率优化 / 指令列表排序与主面板按钮布局",
        ],
    ),
    (
        "0.0.1",
        "2026-12-03",
        [
            "确立版本号体系（从 0.0.1 起步，每次 +0.0.1、满 10 进一）与 /version 更新日志查询",
            "新增「🔮 今日运势」每日一签占卜功能（/fortune 及主菜单按钮）",
            "词云重构为 1080×1080 纯白底高对比紧凑圆形词云，定时播报支持多档间隔与多时间点",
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
