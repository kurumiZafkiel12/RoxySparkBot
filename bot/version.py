from __future__ import annotations

__version__ = "0.0.1"

RELEASE_NOTES: list[tuple[str, str, list[str]]] = [
    (
        "0.0.1",
        "2026-12-03",
        [
            "确立版本号体系（从 0.0.1 起步，每次 +0.0.1、满 10 进一）与 /version 更新日志查询",
            "新增「🔮 今日运势」每日一签占卜功能（/fortune 及群面板按钮）",
            "词云重构为 1080×1080 纯白底高对比紧凑圆形词云，合并单条图文 #WordCloud 活跃榜",
            "定时播报扩展每 2/4/6/8/12 小时与每日 12:00~23:00 多时间点预设",
            "按私聊/群组分场景精简 / 命令菜单，去除重复按钮、统一全局 /cancel 并打通私聊 /lottery",
            "包含群发言统计/词云、常规与指定名单定时抽奖、2x 超采样 /q 气泡贴纸及一键部署升级",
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
