from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from .database import Database


@dataclass(frozen=True)
class LotteryRecord:
    id: int
    chat_id: int
    creator_id: int
    message_id: int | None
    prize_title: str
    prize_desc: str
    winner_count: int
    draw_mode: str  # 'time' | 'count' | 'manual'
    draw_at: str | None
    target_count: int | None
    req_in_chat: bool
    req_channel_id: str | None
    req_min_msgs: int
    req_min_days: int
    roster_only: bool
    status: str  # 'active' | 'drawn' | 'cancelled'
    created_at: str
    drawn_at: str | None


@dataclass(frozen=True)
class ParticipantRecord:
    lottery_id: int
    user_id: int
    display_name: str
    username: str
    joined_at: str


@dataclass(frozen=True)
class WinnerRecord:
    lottery_id: int
    user_id: int
    display_name: str
    notified: bool


def _row_to_lottery(row) -> LotteryRecord:
    return LotteryRecord(
        id=int(row["id"]),
        chat_id=int(row["chat_id"]),
        creator_id=int(row["creator_id"]),
        message_id=int(row["message_id"]) if row["message_id"] is not None else None,
        prize_title=str(row["prize_title"]),
        prize_desc=str(row["prize_desc"] or ""),
        winner_count=int(row["winner_count"]),
        draw_mode=str(row["draw_mode"]),
        draw_at=str(row["draw_at"]) if row["draw_at"] is not None else None,
        target_count=int(row["target_count"]) if row["target_count"] is not None else None,
        req_in_chat=bool(row["req_in_chat"]),
        req_channel_id=str(row["req_channel_id"]) if row["req_channel_id"] else None,
        req_min_msgs=int(row["req_min_msgs"]),
        req_min_days=int(row["req_min_days"]),
        roster_only=bool(row["roster_only"]) if "roster_only" in row.keys() else False,
        status=str(row["status"]),
        created_at=str(row["created_at"]),
        drawn_at=str(row["drawn_at"]) if row["drawn_at"] is not None else None,
    )


class LotteryRepo:
    """群抽奖持久化与原子状态流转数据访问层。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_lottery(
        self,
        *,
        chat_id: int,
        creator_id: int,
        prize_title: str,
        prize_desc: str = "",
        winner_count: int = 1,
        draw_mode: str = "manual",
        draw_at: str | None = None,
        target_count: int | None = None,
        req_in_chat: bool = True,
        req_channel_id: str | None = None,
        req_min_msgs: int = 0,
        req_min_days: int = 7,
        roster_only: bool = False,
    ) -> LotteryRecord:
        async with self.db.write_lock:
            cur = await self.db.conn.execute(
                """
                INSERT INTO lotteries (
                    chat_id, creator_id, prize_title, prize_desc, winner_count,
                    draw_mode, draw_at, target_count,
                    req_in_chat, req_channel_id, req_min_msgs, req_min_days, roster_only, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')
                """,
                (
                    chat_id,
                    creator_id,
                    prize_title,
                    prize_desc,
                    winner_count,
                    draw_mode,
                    draw_at,
                    target_count,
                    1 if req_in_chat else 0,
                    req_channel_id,
                    req_min_msgs,
                    req_min_days,
                    1 if roster_only else 0,
                ),
            )
            lottery_id = int(cur.lastrowid)
            await self.db.conn.commit()
        record = await self.get_lottery(lottery_id)
        assert record is not None
        return record

    async def set_message_id(self, lottery_id: int, message_id: int) -> None:
        async with self.db.write_lock:
            await self.db.conn.execute(
                "UPDATE lotteries SET message_id = ? WHERE id = ?",
                (message_id, lottery_id),
            )
            await self.db.conn.commit()

    async def get_lottery(self, lottery_id: int) -> LotteryRecord | None:
        async with self.db.conn.execute(
            "SELECT * FROM lotteries WHERE id = ?", (lottery_id,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_lottery(row) if row else None

    async def list_active_lotteries(self, chat_id: int | None = None) -> list[LotteryRecord]:
        if chat_id is None:
            sql = "SELECT * FROM lotteries WHERE status = 'active' ORDER BY id ASC"
            params: tuple[object, ...] = ()
        else:
            sql = "SELECT * FROM lotteries WHERE status = 'active' AND chat_id = ? ORDER BY id DESC"
            params = (chat_id,)
        async with self.db.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [_row_to_lottery(r) for r in rows]

    async def list_recent_lotteries(
        self, chat_id: int, limit: int = 5
    ) -> list[LotteryRecord]:
        async with self.db.conn.execute(
            "SELECT * FROM lotteries WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (chat_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_lottery(r) for r in rows]

    async def add_participant(
        self,
        lottery_id: int,
        user_id: int,
        display_name: str,
        username: str = "",
        *,
        now: datetime | None = None,
    ) -> tuple[bool, int]:
        """返回 (是否新增成功, 当前总参与人数)。"""
        async with self.db.transaction():
            checked_at = now or datetime.now(timezone.utc)
            cur = await self.db.conn.execute(
                """
                INSERT OR IGNORE INTO lottery_participants (lottery_id, user_id, display_name, username)
                SELECT id, ?, ?, ? FROM lotteries
                WHERE id = ? AND status = 'active' AND roster_only = 0
                    AND (draw_mode != 'time' OR julianday(draw_at) > julianday(?))
                """,
                (user_id, display_name, username, lottery_id, checked_at.isoformat()),
            )
            inserted = (cur.rowcount or 0) > 0
            total = await self.get_participant_count(lottery_id)
        return inserted, total

    async def add_participants_bulk(
        self,
        lottery_id: int,
        participants: list[tuple[int, str]],
    ) -> int:
        """批量写入指定名单参与者（自动去重），返回当前总人数。"""
        async with self.db.write_lock:
            if participants:
                await self.db.conn.executemany(
                    """
                    INSERT OR IGNORE INTO lottery_participants (lottery_id, user_id, display_name, username)
                    VALUES (?, ?, ?, '')
                    """,
                    [(lottery_id, uid, name[:64]) for uid, name in participants],
                )
            async with self.db.conn.execute(
                "SELECT COUNT(*) AS cnt FROM lottery_participants WHERE lottery_id = ?",
                (lottery_id,),
            ) as cnt_cur:
                row = await cnt_cur.fetchone()
                total = int(row["cnt"]) if row else 0
            await self.db.conn.commit()
        return total

    async def get_participant_count(self, lottery_id: int) -> int:
        async with self.db.conn.execute(
            "SELECT COUNT(*) AS cnt FROM lottery_participants WHERE lottery_id = ?",
            (lottery_id,),
        ) as cur:
            row = await cur.fetchone()
            return int(row["cnt"]) if row else 0

    async def list_participants(self, lottery_id: int) -> list[ParticipantRecord]:
        async with self.db.conn.execute(
            """
            SELECT lottery_id, user_id, display_name, username, joined_at
            FROM lottery_participants
            WHERE lottery_id = ?
            ORDER BY joined_at ASC, user_id ASC
            """,
            (lottery_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            ParticipantRecord(
                lottery_id=int(r["lottery_id"]),
                user_id=int(r["user_id"]),
                display_name=str(r["display_name"] or f"User {r['user_id']}"),
                username=str(r["username"] or ""),
                joined_at=str(r["joined_at"]),
            )
            for r in rows
        ]

    async def try_mark_drawn(self, lottery_id: int) -> bool:
        """原子状态切换 active -> drawn，防止定时/满员/手动并发重复开奖。"""
        async with self.db.transaction():
            return await self._mark_drawn(lottery_id)

    async def _mark_drawn(self, lottery_id: int) -> bool:
        cur = await self.db.conn.execute(
            """
            UPDATE lotteries
            SET status = 'drawn', drawn_at = ?
            WHERE id = ? AND status = 'active'
            """,
            (datetime.now(timezone.utc).isoformat(), lottery_id),
        )
        return cur.rowcount == 1

    async def draw_if_active(
        self,
        lottery_id: int,
        sample: Callable[[list[ParticipantRecord], int], list[ParticipantRecord]],
    ) -> tuple[LotteryRecord, list[ParticipantRecord], int] | None:
        async with self.db.transaction():
            lottery = await self.get_lottery(lottery_id)
            if not lottery or lottery.status != "active":
                return None
            participants = await self.list_participants(lottery_id)
            count = min(max(1, lottery.winner_count), len(participants))
            winners = sample(participants, count)
            if winners:
                await self.db.conn.executemany(
                    """
                    INSERT INTO lottery_winners (lottery_id, user_id, display_name, notified)
                    VALUES (?, ?, ?, 0)
                    """,
                    [(lottery_id, winner.user_id, winner.display_name) for winner in winners],
                )
            await self._mark_drawn(lottery_id)
            drawn = await self.get_lottery(lottery_id)
            assert drawn is not None
            return drawn, winners, len(participants)

    async def try_cancel(self, lottery_id: int) -> bool:
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self.db.write_lock:
            cur = await self.db.conn.execute(
                """
                UPDATE lotteries
                SET status = 'cancelled', drawn_at = ?
                WHERE id = ? AND status = 'active'
                """,
                (now_iso, lottery_id),
            )
            await self.db.conn.commit()
            return (cur.rowcount or 0) == 1

    async def mark_winner_notified(self, lottery_id: int, user_id: int) -> None:
        async with self.db.write_lock:
            await self.db.conn.execute(
                "UPDATE lottery_winners SET notified = 1 WHERE lottery_id = ? AND user_id = ?",
                (lottery_id, user_id),
            )
            await self.db.conn.commit()

    async def list_winners(self, lottery_id: int) -> list[WinnerRecord]:
        async with self.db.conn.execute(
            """
            SELECT lottery_id, user_id, display_name, notified
            FROM lottery_winners
            WHERE lottery_id = ?
            ORDER BY user_id ASC
            """,
            (lottery_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            WinnerRecord(
                lottery_id=int(r["lottery_id"]),
                user_id=int(r["user_id"]),
                display_name=str(r["display_name"]),
                notified=bool(r["notified"]),
            )
            for r in rows
        ]
