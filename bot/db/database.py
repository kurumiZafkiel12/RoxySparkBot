from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS chat_settings (
    chat_id INTEGER PRIMARY KEY,
    chat_title TEXT NOT NULL DEFAULT '',
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    wc_schedule_type TEXT NOT NULL DEFAULT 'off',
    wc_schedule_hour INTEGER NOT NULL DEFAULT 22,
    wc_schedule_minute INTEGER NOT NULL DEFAULT 0,
    wc_schedule_weekday INTEGER NOT NULL DEFAULT 6,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_daily_stats (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    stat_date TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    msg_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id, stat_date)
);

CREATE INDEX IF NOT EXISTS idx_user_daily_stats_chat_date
    ON user_daily_stats (chat_id, stat_date);

CREATE TABLE IF NOT EXISTS chat_daily_words (
    chat_id INTEGER NOT NULL,
    stat_date TEXT NOT NULL,
    word TEXT NOT NULL,
    freq INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, stat_date, word)
);

CREATE INDEX IF NOT EXISTS idx_chat_daily_words_chat_date
    ON chat_daily_words (chat_id, stat_date);

CREATE TABLE IF NOT EXISTS chat_stopwords (
    chat_id INTEGER NOT NULL,
    word TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (chat_id, word)
);

CREATE TABLE IF NOT EXISTS lotteries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    creator_id INTEGER NOT NULL,
    message_id INTEGER,
    prize_title TEXT NOT NULL,
    prize_desc TEXT NOT NULL DEFAULT '',
    winner_count INTEGER NOT NULL DEFAULT 1,
    draw_mode TEXT NOT NULL DEFAULT 'manual',
    draw_at TEXT,
    target_count INTEGER,
    req_in_chat INTEGER NOT NULL DEFAULT 1,
    req_channel_id TEXT,
    req_min_msgs INTEGER NOT NULL DEFAULT 0,
    req_min_days INTEGER NOT NULL DEFAULT 7,
    roster_only INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    drawn_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_lotteries_status_draw_at
    ON lotteries (status, draw_at);

CREATE INDEX IF NOT EXISTS idx_lotteries_chat_status
    ON lotteries (chat_id, status);

CREATE TABLE IF NOT EXISTS lottery_participants (
    lottery_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    joined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (lottery_id, user_id),
    FOREIGN KEY (lottery_id) REFERENCES lotteries(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS lottery_winners (
    lottery_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    notified INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (lottery_id, user_id),
    FOREIGN KEY (lottery_id) REFERENCES lotteries(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS acg_subscriptions (
    chat_id INTEGER PRIMARY KEY,
    cat_anime INTEGER NOT NULL DEFAULT 1,
    cat_manga INTEGER NOT NULL DEFAULT 1,
    cat_game INTEGER NOT NULL DEFAULT 1,
    schedule_type TEXT NOT NULL DEFAULT 'off',
    hour INTEGER NOT NULL DEFAULT 12,
    minute INTEGER NOT NULL DEFAULT 0,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class Database:
    """轻量级异步 SQLite WAL 封装，面向低内存 VPS 优化。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database 尚未连接，请先调用 await db.connect()。")
        return self._conn

    @property
    def write_lock(self) -> asyncio.Lock:
        return self._write_lock

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        async with self.write_lock:
            try:
                await self.conn.execute("BEGIN IMMEDIATE")
                yield
                await self.conn.commit()
            except BaseException:
                await self.conn.rollback()
                raise

    async def connect(self) -> None:
        if self._conn is not None:
            return
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA synchronous=NORMAL;")
        await self._conn.execute("PRAGMA busy_timeout=5000;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._conn.execute("PRAGMA cache_size=-4000;")
        await self._conn.execute("PRAGMA temp_store=MEMORY;")
        await self._conn.executescript(SCHEMA_SQL)
        await self._ensure_migrations()
        await self._conn.commit()

    async def _ensure_migrations(self) -> None:
        """向后兼容旧库：自动补齐新增列，避免线上已有 SQLite 升级报错。"""
        async with self.conn.execute("PRAGMA table_info(lotteries);") as cur:
            cols = {str(r["name"]) for r in await cur.fetchall()}
        if "roster_only" not in cols:
            await self.conn.execute(
                "ALTER TABLE lotteries ADD COLUMN roster_only INTEGER NOT NULL DEFAULT 0;"
            )
        async with self.conn.execute("PRAGMA table_info(chat_settings);") as cur:
            cs_cols = {str(r["name"]) for r in await cur.fetchall()}
        if "chat_title" not in cs_cols:
            await self.conn.execute(
                "ALTER TABLE chat_settings ADD COLUMN chat_title TEXT NOT NULL DEFAULT '';"
            )

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def get_journal_mode(self) -> str:
        async with self.conn.execute("PRAGMA journal_mode;") as cursor:
            row = await cursor.fetchone()
            return str(row[0]).lower() if row else ""
