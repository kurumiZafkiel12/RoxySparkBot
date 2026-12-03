from __future__ import annotations

from dataclasses import dataclass

from .database import Database


@dataclass(frozen=True)
class AcgSubscription:
    chat_id: int
    cat_anime: bool = True
    cat_manga: bool = True
    cat_game: bool = True
    schedule_type: str = "off"  # 'off' | 'daily' | 'interval'
    hour: int = 12
    minute: int = 0
    timezone: str = "Asia/Shanghai"

    @property
    def enabled_categories(self) -> list[str]:
        cats: list[str] = []
        if self.cat_anime:
            cats.append("anime")
        if self.cat_manga:
            cats.append("manga")
        if self.cat_game:
            cats.append("game")
        return cats


class AcgRepo:
    """动漫 / 漫画 / 游戏定时推送订阅数据访问层。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def get_subscription(
        self, chat_id: int, default_tz: str = "Asia/Shanghai"
    ) -> AcgSubscription:
        async with self.db.conn.execute(
            """
            SELECT chat_id, cat_anime, cat_manga, cat_game, schedule_type, hour, minute, timezone
            FROM acg_subscriptions
            WHERE chat_id = ?
            """,
            (chat_id,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return AcgSubscription(chat_id=chat_id, timezone=default_tz)
        return AcgSubscription(
            chat_id=int(row["chat_id"]),
            cat_anime=bool(row["cat_anime"]),
            cat_manga=bool(row["cat_manga"]),
            cat_game=bool(row["cat_game"]),
            schedule_type=str(row["schedule_type"]),
            hour=int(row["hour"]),
            minute=int(row["minute"]),
            timezone=str(row["timezone"]),
        )

    async def save_subscription(self, sub: AcgSubscription) -> AcgSubscription:
        async with self.db.write_lock:
            await self.db.conn.execute(
                """
                INSERT INTO acg_subscriptions (
                    chat_id, cat_anime, cat_manga, cat_game, schedule_type, hour, minute, timezone, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(chat_id) DO UPDATE SET
                    cat_anime = excluded.cat_anime,
                    cat_manga = excluded.cat_manga,
                    cat_game = excluded.cat_game,
                    schedule_type = excluded.schedule_type,
                    hour = excluded.hour,
                    minute = excluded.minute,
                    timezone = excluded.timezone,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    sub.chat_id,
                    int(sub.cat_anime),
                    int(sub.cat_manga),
                    int(sub.cat_game),
                    sub.schedule_type,
                    sub.hour,
                    sub.minute,
                    sub.timezone,
                ),
            )
            await self.db.conn.commit()
        return sub

    async def list_active_subscriptions(self) -> list[AcgSubscription]:
        async with self.db.conn.execute(
            """
            SELECT chat_id, cat_anime, cat_manga, cat_game, schedule_type, hour, minute, timezone
            FROM acg_subscriptions
            WHERE schedule_type IN ('daily', 'interval')
              AND (cat_anime = 1 OR cat_manga = 1 OR cat_game = 1)
            """
        ) as cur:
            rows = await cur.fetchall()
        return [
            AcgSubscription(
                chat_id=int(r["chat_id"]),
                cat_anime=bool(r["cat_anime"]),
                cat_manga=bool(r["cat_manga"]),
                cat_game=bool(r["cat_game"]),
                schedule_type=str(r["schedule_type"]),
                hour=int(r["hour"]),
                minute=int(r["minute"]),
                timezone=str(r["timezone"]),
            )
            for r in rows
        ]
