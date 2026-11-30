from __future__ import annotations

import getpass
import os
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TOKEN_PATTERN = re.compile(r"^\d{6,15}:[A-Za-z0-9_-]{20,}$")


def validate_bot_token(token: str) -> bool:
    return bool(TOKEN_PATTERN.match(token.strip()))


def build_env_content(
    *,
    bot_token: str,
    default_timezone: str = "Asia/Shanghai",
    word_retention_days: int = 90,
    render_concurrency: int = 2,
    log_level: str = "INFO",
) -> str:
    return (
        "# 由 RoxySparkBot 交互式向导自动生成（请勿提交到 Git 仓库）\n"
        f"BOT_TOKEN={bot_token.strip()}\n"
        "DB_PATH=data/roxyspark.db\n"
        "AVATAR_CACHE_DIR=data/cache/avatars\n"
        f"DEFAULT_TIMEZONE={default_timezone.strip() or 'Asia/Shanghai'}\n"
        f"RENDER_CONCURRENCY={max(1, min(4, int(render_concurrency)))}\n"
        f"WORD_RETENTION_DAYS={max(7, int(word_retention_days))}\n"
        "FONT_PATH=\n"
        "BOLD_FONT_PATH=\n"
        "EMOJI_FONT_PATH=\n"
        "CUSTOM_STOPWORDS_PATH=\n"
        f"LOG_LEVEL={log_level.strip().upper() or 'INFO'}\n"
    )


def write_env_file(env_path: Path, content: str) -> None:
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(env_path, 0o600)
        except OSError:
            pass


def prompt_with_default(label: str, default: str) -> str:
    raw = input(f"{label} [默认: {default}]: ").strip()
    return raw if raw else default


def run_interactive_setup(env_path: Path | None = None) -> Path:
    target = env_path or (PROJECT_ROOT / ".env")
    print("=" * 56)
    print("  ✨ RoxySparkBot 交互式配置向导")
    print("=" * 56)
    print("提示：请先在 Telegram @BotFather 创建 Bot 获取 Token，")
    print("并在 Bot Settings -> Group Privacy 中选择 Turn off。\n")

    if target.exists():
        overwrite = input(f"检测到已有配置文件 {target}，是否覆盖？(y/N): ").strip().lower()
        if overwrite not in {"y", "yes"}:
            print("已保留现有 .env 配置。")
            return target

    while True:
        token = getpass.getpass("1) 请输入 Telegram BOT_TOKEN（输入时隐藏回显）: ").strip()
        if validate_bot_token(token):
            break
        print("   ⚠️ Token 格式看起来不正确（应形如 123456789:AAH...），请重新输入。")

    tz = prompt_with_default("2) 默认群时区", "Asia/Shanghai")

    while True:
        days_raw = prompt_with_default("3) 词频聚合数据保留天数（不存原文）", "90")
        if days_raw.isdigit() and int(days_raw) >= 7:
            retention_days = int(days_raw)
            break
        print("   ⚠️ 请输入 >= 7 的整数。")

    while True:
        conc_raw = prompt_with_default("4) 最大并发渲染数（1.9G VPS 建议 2）", "2")
        if conc_raw.isdigit() and 1 <= int(conc_raw) <= 4:
            concurrency = int(conc_raw)
            break
        print("   ⚠️ 请输入 1~4 之间的整数。")

    log_level = prompt_with_default("5) 日志级别 (INFO/DEBUG/WARNING)", "INFO").upper()

    content = build_env_content(
        bot_token=token,
        default_timezone=tz,
        word_retention_days=retention_days,
        render_concurrency=concurrency,
        log_level=log_level,
    )
    write_env_file(target, content)
    print(f"\n✅ 配置已安全写入: {target}")
    print("接下来你可以运行:")
    print("  • Docker 启动: docker compose up -d --build")
    print("  • 本地启动:    python -m bot.main")
    return target


if __name__ == "__main__":
    try:
        run_interactive_setup()
    except KeyboardInterrupt:
        print("\n已取消配置。")
        sys.exit(1)
