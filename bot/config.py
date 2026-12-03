from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    bot_token: str
    db_path: Path
    avatar_cache_dir: Path
    default_timezone: str = "Asia/Shanghai"
    render_concurrency: int = 2
    word_retention_days: int = 90
    font_path: str = ""
    bold_font_path: str = ""
    emoji_font_path: str = ""
    custom_stopwords_path: str = ""
    log_level: str = "INFO"
    owner_ids: frozenset[int] = frozenset()

    @classmethod
    def from_env(cls, require_token: bool = True) -> "Config":
        load_dotenv()

        token = os.getenv("BOT_TOKEN", "").strip()
        if require_token and not token:
            raise ValueError("缺少环境变量 BOT_TOKEN，请检查 .env 或环境变量配置。")

        db_raw = os.getenv("DB_PATH", "data/roxyspark.db").strip() or "data/roxyspark.db"
        db_path = Path(db_raw)
        if not db_path.is_absolute():
            db_path = PROJECT_ROOT / db_path

        cache_raw = (
            os.getenv("AVATAR_CACHE_DIR", "data/cache/avatars").strip()
            or "data/cache/avatars"
        )
        avatar_cache_dir = Path(cache_raw)
        if not avatar_cache_dir.is_absolute():
            avatar_cache_dir = PROJECT_ROOT / avatar_cache_dir

        render_concurrency = max(1, min(4, int(os.getenv("RENDER_CONCURRENCY", "2"))))
        word_retention_days = max(7, int(os.getenv("WORD_RETENTION_DAYS", "90")))
        raw_owners = os.getenv("BOT_OWNER_IDS", "").replace("，", ",").replace(" ", ",")
        owner_ids = frozenset(
            int(tok) for tok in raw_owners.split(",") if tok.strip().isdigit()
        )

        default_timezone = os.getenv("DEFAULT_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai"
        try:
            ZoneInfo(default_timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError(f"DEFAULT_TIMEZONE 无效：{default_timezone}。请填写 IANA 时区，例如 Asia/Shanghai。") from exc

        return cls(
            bot_token=token,
            db_path=db_path,
            avatar_cache_dir=avatar_cache_dir,
            default_timezone=default_timezone,
            render_concurrency=render_concurrency,
            word_retention_days=word_retention_days,
            font_path=os.getenv("FONT_PATH", "").strip(),
            bold_font_path=os.getenv("BOLD_FONT_PATH", "").strip(),
            emoji_font_path=os.getenv("EMOJI_FONT_PATH", "").strip(),
            custom_stopwords_path=os.getenv("CUSTOM_STOPWORDS_PATH", "").strip(),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
            owner_ids=owner_ids,
        )
