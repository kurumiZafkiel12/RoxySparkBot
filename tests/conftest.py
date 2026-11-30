from __future__ import annotations

from pathlib import Path

import pytest

from bot.db import Database, LotteryRepo, StatsRepo


@pytest.fixture
async def db(tmp_path: Path):
    database = Database(tmp_path / "test_roxyspark.db")
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def stats_repo(db: Database) -> StatsRepo:
    return StatsRepo(db)


@pytest.fixture
def lottery_repo(db: Database) -> LotteryRepo:
    return LotteryRepo(db)
