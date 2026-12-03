from __future__ import annotations

import sqlite3

import pytest

from bot.db import Database, LotteryRepo, StatsRepo


async def test_failed_word_update_does_not_commit_a_partial_message(db, stats_repo):
    await db.conn.execute("""
        CREATE TRIGGER reject_word BEFORE INSERT ON chat_daily_words
        BEGIN SELECT RAISE(ABORT, 'word storage failed'); END
    """)
    await db.conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        await stats_repo.record_message(-1001, 101, "群友", "", "2026-12-03", ["词频"])
    await stats_repo.upsert_chat_info(-1001, "独立写入")
    assert await stats_repo.get_period_summary(-1001) == (0, 0)

async def test_sqlite_wal_mode(db: Database):
    mode = await db.get_journal_mode()
    assert mode == "wal"


async def test_stats_repo_record_and_query(stats_repo: StatsRepo):
    await stats_repo.record_message(
        chat_id=-1001,
        user_id=101,
        display_name="洛琪希",
        username="roxy",
        stat_date="2026-11-30",
        words=["爆裂", "魔法", "爆裂"],
    )
    await stats_repo.record_message(
        chat_id=-1001,
        user_id=102,
        display_name="和真",
        username="kazuma",
        stat_date="2026-11-30",
        words=["魔法", "冒险"],
    )

    entries, total = await stats_repo.get_ranking(-1001, "2026-11-30", "2026-11-30")
    assert total == 2
    assert len(entries) == 2

    freqs = await stats_repo.get_word_frequencies(-1001, "2026-11-30", "2026-11-30")
    assert freqs["爆裂"] == 2
    assert freqs["魔法"] == 2
    assert freqs["冒险"] == 1

    count = await stats_repo.get_user_msg_count(-1001, 101, "2026-11-24", "2026-11-30")
    assert count == 1


async def test_lottery_repo_atomic_draw(lottery_repo: LotteryRepo):
    lot = await lottery_repo.create_lottery(
        chat_id=-1001,
        creator_id=1,
        prize_title="Steam 礼物卡",
        winner_count=1,
        draw_mode="manual",
    )
    inserted1, total1 = await lottery_repo.add_participant(lot.id, 101, "洛琪希", "roxy")
    inserted2, total2 = await lottery_repo.add_participant(lot.id, 101, "洛琪希", "roxy")
    assert inserted1 is True
    assert total1 == 1
    assert inserted2 is False
    assert total2 == 1

    assert await lottery_repo.try_mark_drawn(lot.id) is True
    assert await lottery_repo.try_mark_drawn(lot.id) is False


async def test_known_groups_upsert_and_list(stats_repo: StatsRepo):
    await stats_repo.upsert_chat_info(-100555, "魔法大学交流群")
    await stats_repo.upsert_chat_info(-100555, "魔法大学交流群·改")
    await stats_repo.upsert_chat_info(12345, "私聊不应入群列表")
    groups = await stats_repo.list_known_groups()
    assert groups == [(-100555, "魔法大学交流群·改")]
