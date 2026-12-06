from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable

from .database import Database


@dataclass(frozen=True)
class ChatSchedule:
    chat_id: int
    timezone: str
    schedule_type: str  # 'off' | 'daily' | 'weekly'
    hour: int
    minute: int
    weekday: int  # 0=Mon .. 6=Sun


@dataclass(frozen=True)
class RankEntry:
    user_id: int
    display_name: str
    username: str
    msg_count: int


class StatsRepo:
    """群发言统计、词频聚合与定时播报设置数据访问层。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def record_message(
        self,
        chat_id: int,
        user_id: int,
        display_name: str,
        username: str,
        stat_date: str,
        words: Iterable[str],
    ) -> None:
        word_counts = Counter(words)
        async with self.db.transaction():
            await self.db.conn.execute(
                """
                INSERT INTO user_daily_stats (chat_id, user_id, stat_date, display_name, username, msg_count)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(chat_id, user_id, stat_date) DO UPDATE SET
                    msg_count = msg_count + 1,
                    display_name = excluded.display_name,
                    username = excluded.username
                """,
                (chat_id, user_id, stat_date, display_name, username),
            )
            if word_counts:
                await self.db.conn.executemany(
                    """
                    INSERT INTO chat_daily_words (chat_id, stat_date, word, freq)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(chat_id, stat_date, word) DO UPDATE SET
                        freq = freq + excluded.freq
                    """,
                    [(chat_id, stat_date, w, c) for w, c in word_counts.items()],
                )

    async def get_ranking(
        self,
        chat_id: int,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 15,
    ) -> tuple[list[RankEntry], int]:
        where_clauses = ["chat_id = ?"]
        params: list[object] = [chat_id]
        if start_date is not None:
            where_clauses.append("stat_date >= ?")
            params.append(start_date)
        if end_date is not None:
            where_clauses.append("stat_date <= ?")
            params.append(end_date)
        where_sql = " AND ".join(where_clauses)

        async with self.db.conn.execute(
            f"SELECT COALESCE(SUM(msg_count), 0) AS total FROM user_daily_stats WHERE {where_sql}",
            params,
        ) as cur:
            row = await cur.fetchone()
            total = int(row["total"]) if row else 0

        if total == 0:
            return [], 0

        sql = f"""
            SELECT
                user_id,
                MAX(display_name) AS display_name,
                MAX(username) AS username,
                SUM(msg_count) AS total_msgs
            FROM user_daily_stats
            WHERE {where_sql}
            GROUP BY user_id
            ORDER BY total_msgs DESC, user_id ASC
            LIMIT ?
        """
        async with self.db.conn.execute(sql, [*params, limit]) as cur:
            rows = await cur.fetchall()

        entries = [
            RankEntry(
                user_id=int(r["user_id"]),
                display_name=str(r["display_name"] or f"User {r['user_id']}"),
                username=str(r["username"] or ""),
                msg_count=int(r["total_msgs"]),
            )
            for r in rows
        ]
        return entries, total

    async def get_period_summary(
        self,
        chat_id: int,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> tuple[int, int]:
        """返回指定时间段内的 (活跃发言人数, 总发言条数)。"""
        where_clauses = ["chat_id = ?"]
        params: list[object] = [chat_id]
        if start_date is not None:
            where_clauses.append("stat_date >= ?")
            params.append(start_date)
        if end_date is not None:
            where_clauses.append("stat_date <= ?")
            params.append(end_date)
        where_sql = " AND ".join(where_clauses)
        async with self.db.conn.execute(
            f"""
            SELECT
                COUNT(DISTINCT user_id) AS user_count,
                COALESCE(SUM(msg_count), 0) AS total_msgs
            FROM user_daily_stats
            WHERE {where_sql}
            """,
            params,
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return 0, 0
        return int(row["user_count"] or 0), int(row["total_msgs"] or 0)

    async def get_word_frequencies(
        self,
        chat_id: int,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 200,
    ) -> dict[str, int]:
        where_clauses = ["chat_id = ?"]
        params: list[object] = [chat_id]
        if start_date is not None:
            where_clauses.append("stat_date >= ?")
            params.append(start_date)
        if end_date is not None:
            where_clauses.append("stat_date <= ?")
            params.append(end_date)
        where_sql = " AND ".join(where_clauses)

        sql = f"""
            SELECT word, SUM(freq) AS total_freq
            FROM chat_daily_words
            WHERE {where_sql}
            GROUP BY word
            ORDER BY total_freq DESC, word ASC
            LIMIT ?
        """
        async with self.db.conn.execute(sql, [*params, limit]) as cur:
            rows = await cur.fetchall()
        return {str(r["word"]): int(r["total_freq"]) for r in rows}

    async def get_user_msg_count(
        self,
        chat_id: int,
        user_id: int,
        start_date: str,
        end_date: str | None = None,
    ) -> int:
        where = "chat_id = ? AND user_id = ? AND stat_date >= ?"
        params: list[object] = [chat_id, user_id, start_date]
        if end_date is not None:
            where += " AND stat_date <= ?"
            params.append(end_date)
        async with self.db.conn.execute(
            f"SELECT COALESCE(SUM(msg_count), 0) AS total FROM user_daily_stats WHERE {where}",
            params,
        ) as cur:
            row = await cur.fetchone()
            return int(row["total"]) if row else 0

    async def cleanup_old_words(self, cutoff_date: str) -> int:
        async with self.db.write_lock:
            cur = await self.db.conn.execute(
                "DELETE FROM chat_daily_words WHERE stat_date < ?",
                (cutoff_date,),
            )
            await self.db.conn.commit()
            return cur.rowcount or 0

    async def get_chat_schedule(
        self, chat_id: int, default_tz: str = "Asia/Shanghai"
    ) -> ChatSchedule:
        async with self.db.conn.execute(
            """
            SELECT chat_id, timezone, wc_schedule_type, wc_schedule_hour, wc_schedule_minute, wc_schedule_weekday
            FROM chat_settings
            WHERE chat_id = ?
            """,
            (chat_id,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return ChatSchedule(
                chat_id=chat_id,
                timezone=default_tz,
                schedule_type="off",
                hour=22,
                minute=0,
                weekday=6,
            )
        return ChatSchedule(
            chat_id=int(row["chat_id"]),
            timezone=str(row["timezone"]),
            schedule_type=str(row["wc_schedule_type"]),
            hour=int(row["wc_schedule_hour"]),
            minute=int(row["wc_schedule_minute"]),
            weekday=int(row["wc_schedule_weekday"]),
        )

    async def set_chat_schedule(
        self,
        chat_id: int,
        schedule_type: str,
        hour: int = 22,
        minute: int = 0,
        weekday: int = 6,
        timezone: str = "Asia/Shanghai",
    ) -> ChatSchedule:
        async with self.db.write_lock:
            await self.db.conn.execute(
                """
                INSERT INTO chat_settings (
                    chat_id, timezone, wc_schedule_type, wc_schedule_hour, wc_schedule_minute, wc_schedule_weekday, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(chat_id) DO UPDATE SET
                    timezone = excluded.timezone,
                    wc_schedule_type = excluded.wc_schedule_type,
                    wc_schedule_hour = excluded.wc_schedule_hour,
                    wc_schedule_minute = excluded.wc_schedule_minute,
                    wc_schedule_weekday = excluded.wc_schedule_weekday,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (chat_id, timezone, schedule_type, hour, minute, weekday),
            )
            await self.db.conn.commit()
        return ChatSchedule(
            chat_id=chat_id,
            timezone=timezone,
            schedule_type=schedule_type,
            hour=hour,
            minute=minute,
            weekday=weekday,
        )

    async def list_active_schedules(self) -> list[ChatSchedule]:
        async with self.db.conn.execute(
            """
            SELECT chat_id, timezone, wc_schedule_type, wc_schedule_hour, wc_schedule_minute, wc_schedule_weekday
            FROM chat_settings
            WHERE wc_schedule_type IN ('daily', 'weekly', 'interval')
            """
        ) as cur:
            rows = await cur.fetchall()
        return [
            ChatSchedule(
                chat_id=int(r["chat_id"]),
                timezone=str(r["timezone"]),
                schedule_type=str(r["wc_schedule_type"]),
                hour=int(r["wc_schedule_hour"]),
                minute=int(r["wc_schedule_minute"]),
                weekday=int(r["wc_schedule_weekday"]),
            )
            for r in rows
        ]

    async def add_chat_stopword(self, chat_id: int, word: str) -> bool:
        cleaned = word.strip().lower()
        if not cleaned:
            return False
        async with self.db.write_lock:
            cur = await self.db.conn.execute(
                "INSERT OR IGNORE INTO chat_stopwords (chat_id, word) VALUES (?, ?)",
                (chat_id, cleaned),
            )
            await self.db.conn.commit()
            return (cur.rowcount or 0) > 0

    async def remove_chat_stopword(self, chat_id: int, word: str) -> bool:
        cleaned = word.strip().lower()
        async with self.db.write_lock:
            cur = await self.db.conn.execute(
                "DELETE FROM chat_stopwords WHERE chat_id = ? AND word = ?",
                (chat_id, cleaned),
            )
            await self.db.conn.commit()
            return (cur.rowcount or 0) > 0

    async def upsert_chat_info(self, chat_id: int, chat_title: str) -> None:
        if chat_id >= 0:
            return
        async with self.db.write_lock:
            await self.db.conn.execute(
                """
                INSERT INTO chat_settings (chat_id, chat_title, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(chat_id) DO UPDATE SET
                    chat_title = CASE
                        WHEN excluded.chat_title != '' THEN excluded.chat_title
                        ELSE chat_settings.chat_title
                    END,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (chat_id, chat_title[:100]),
            )
            await self.db.conn.commit()

    async def list_known_groups(self, limit: int = 30) -> list[tuple[int, str]]:
        async with self.db.conn.execute(
            """
            SELECT chat_id, chat_title
            FROM chat_settings
            WHERE chat_id < 0
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            (int(r["chat_id"]), str(r["chat_title"] or f"群组 {r['chat_id']}"))
            for r in rows
        ]

    async def list_chat_stopwords(self, chat_id: int) -> set[str]:
        async with self.db.conn.execute(
            "SELECT word FROM chat_stopwords WHERE chat_id = ? ORDER BY word ASC",
            (chat_id,),
        ) as cur:
            rows = await cur.fetchall()
        return {str(r["word"]) for r in rows}

    async def find_user_id_by_username(
        self, username: str, chat_id: int | None = None
    ) -> int | None:
        cleaned = username.strip().lstrip("@").lower()
        if not cleaned:
            return None
        if chat_id is not None:
            async with self.db.conn.execute(
                """
                SELECT user_id
                FROM user_daily_stats
                WHERE chat_id = ? AND LOWER(username) = ?
                ORDER BY stat_date DESC
                LIMIT 1
                """,
                (chat_id, cleaned),
            ) as cur:
                row = await cur.fetchone()
                if row:
                    return int(row["user_id"])
        async with self.db.conn.execute(
            """
            SELECT user_id
            FROM user_daily_stats
            WHERE LOWER(username) = ?
            ORDER BY stat_date DESC
            LIMIT 1
            """,
            (cleaned,),
        ) as cur:
            row = await cur.fetchone()
        return int(row["user_id"]) if row else None
