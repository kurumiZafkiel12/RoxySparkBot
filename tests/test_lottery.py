from __future__ import annotations

import asyncio
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from html import unescape
from zoneinfo import ZoneInfo

import pytest

from bot.db import LotteryRepo, StatsRepo
from bot.scheduler import SchedulerManager
from bot.services.lottery_service import (
    ButtonRefreshThrottler,
    LotteryService,
    format_draw_time,
    parse_draw_time,
    parse_roster_input,
)
from bot.services.stats_service import StatsService
from bot.services.tokenizer import Tokenizer


async def test_lottery_thresholds_and_dedup(
    stats_repo: StatsRepo, lottery_repo: LotteryRepo
):
    stats_svc = StatsService(stats_repo, Tokenizer())
    lot_svc = LotteryService(lottery_repo, stats_svc)

    now = datetime(2026, 11, 30, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    # 用户 101 发言 2 条，用户 102 发言 0 条
    for text in ("今天群里真热闹啊", "惠惠爆裂魔法最强"):
        await stats_svc.record_text_message(
            chat_id=-1001,
            user_id=101,
            display_name="洛琪希",
            username="roxy",
            text=text,
            now=now,
        )

    lot = await lottery_repo.create_lottery(
        chat_id=-1001,
        creator_id=1,
        prize_title="Steam 礼物卡",
        winner_count=1,
        draw_mode="count",
        target_count=2,
        req_in_chat=True,
        req_channel_id="@red_magic_channel",
        req_min_msgs=2,
        req_min_days=7,
    )

    async def fake_check_member(chat_ref, uid):
        if chat_ref == "@red_magic_channel":
            return uid == 101
        return True

    # 102 发言不足，被拦截
    res_102 = await lot_svc.join_lottery(
        lottery_id=lot.id,
        user_id=102,
        display_name="达克妮斯",
        check_member_fn=fake_check_member,
        now=now,
    )
    assert res_102.ok is False
    assert "发言门槛" in res_102.message

    # 101 满足全部门槛，参与成功
    res_101 = await lot_svc.join_lottery(
        lottery_id=lot.id,
        user_id=101,
        display_name="惠惠",
        check_member_fn=fake_check_member,
        now=now,
    )
    assert res_101.ok is True
    assert res_101.participant_count == 1
    assert res_101.should_auto_draw is False

    # 101 重复参与被防重
    res_101_dup = await lot_svc.join_lottery(
        lottery_id=lot.id,
        user_id=101,
        display_name="惠惠",
        check_member_fn=fake_check_member,
        now=now,
    )
    assert res_101_dup.ok is False
    assert "已经参与过" in res_101_dup.message


async def test_lottery_concurrent_draw_and_fairness(
    stats_repo: StatsRepo, lottery_repo: LotteryRepo
):
    stats_svc = StatsService(stats_repo, Tokenizer())
    lot_svc = LotteryService(lottery_repo, stats_svc)

    lot = await lottery_repo.create_lottery(
        chat_id=-1001,
        creator_id=1,
        prize_title="限定周边",
        winner_count=2,
        draw_mode="manual",
        req_in_chat=False,
    )
    for uid in range(1, 11):
        await lottery_repo.add_participant(lot.id, uid, f"群友{uid}")

    # 模拟定时/满员/手动同时触发开奖，必须仅执行一次
    r1, r2, r3 = await asyncio.gather(
        lot_svc.draw_lottery(lot.id),
        lot_svc.draw_lottery(lot.id),
        lot_svc.draw_lottery(lot.id),
    )
    executed_results = [r for r in (r1, r2, r3) if r.executed]
    assert len(executed_results) == 1
    draw_res = executed_results[0]
    assert len(draw_res.winners) == 2
    assert len({w.user_id for w in draw_res.winners}) == 2
    assert draw_res.total_participants == 10

    saved_winners = await lottery_repo.list_winners(lot.id)
    assert len(saved_winners) == 2


async def test_failed_winner_write_rolls_back_entire_draw(stats_repo, lottery_repo):
    service = LotteryService(lottery_repo, StatsService(stats_repo, Tokenizer()))
    lot = await lottery_repo.create_lottery(
        chat_id=-1001, creator_id=1, prize_title="奖品", winner_count=2,
    )
    for user_id in (101, 102):
        await lottery_repo.add_participant(lot.id, user_id, f"群友{user_id}")
    await lottery_repo.db.conn.execute("""
        CREATE TRIGGER reject_winner BEFORE INSERT ON lottery_winners
        WHEN NEW.user_id = 102
        BEGIN SELECT RAISE(ABORT, 'winner storage failed'); END
    """)
    await lottery_repo.db.conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        await service.draw_lottery(lot.id)
    assert (await lottery_repo.get_lottery(lot.id)).status == "active"
    assert await lottery_repo.list_winners(lot.id) == []

    await lottery_repo.db.conn.execute("DROP TRIGGER reject_winner")
    await lottery_repo.db.conn.commit()
    assert (await service.draw_lottery(lot.id)).executed
    assert len(await lottery_repo.list_winners(lot.id)) == 2


async def test_join_rechecks_status_after_membership_lookup(stats_repo, lottery_repo):
    service = LotteryService(lottery_repo, StatsService(stats_repo, Tokenizer()))
    lot = await lottery_repo.create_lottery(chat_id=-1001, creator_id=1, prize_title="奖品")
    await lottery_repo.add_participant(lot.id, 101, "已报名")
    checking, finished = asyncio.Event(), asyncio.Event()

    async def check_member(chat_id, user_id):
        checking.set()
        await finished.wait()
        return True

    join = asyncio.create_task(service.join_lottery(
        lottery_id=lot.id, user_id=102, display_name="等待报名", check_member_fn=check_member,
    ))
    try:
        await asyncio.wait_for(checking.wait(), 2)
        draw = await service.draw_lottery(lot.id)
    finally:
        finished.set()
        joined = await join
    assert draw.total_participants == joined.participant_count == 1
    assert not joined.ok
    assert await lottery_repo.get_participant_count(lot.id) == 1


async def test_timed_lottery_stops_registration_at_deadline(stats_repo, lottery_repo):
    service = LotteryService(lottery_repo, StatsService(stats_repo, Tokenizer()))
    deadline = datetime(2026, 12, 3, 22, tzinfo=ZoneInfo("Asia/Shanghai"))
    lot = await lottery_repo.create_lottery(
        chat_id=-1001, creator_id=1, prize_title="奖品",
        draw_mode="time", draw_at=deadline.isoformat(), req_in_chat=False,
    )
    assert (await service.join_lottery(
        lottery_id=lot.id, user_id=101, display_name="准时报名", now=deadline - timedelta(seconds=1),
    )).ok
    assert not (await service.join_lottery(
        lottery_id=lot.id, user_id=102, display_name="迟到报名", now=deadline,
    )).ok
    assert await lottery_repo.add_participant(lot.id, 103, "写入时超时", now=deadline) == (False, 1)


async def test_long_winner_list_fits_telegram_and_uses_configured_timezone(stats_repo, lottery_repo):
    service = LotteryService(lottery_repo, StatsService(stats_repo, Tokenizer(), "Asia/Tokyo"))
    lot = await lottery_repo.create_lottery(
        chat_id=-1001, creator_id=1, prize_title="奖品", prize_desc="📝" * 300,
        winner_count=50, draw_mode="time", draw_at="2099-12-03T21:00:00+09:00",
    )
    for user_id in range(1000000000, 1000000050):
        await lottery_repo.add_participant(lot.id, user_id, "😀" * 64)
    result = await service.draw_lottery(lot.id)
    card = service.format_card_html(result.lottery, result.total_participants, result.winners)
    pages = service.format_announcement_pages(result.lottery, result.winners, result.total_participants)
    assert "2099-12-03 21:00" in card
    assert len(pages) == 3
    for text in (card, *pages):
        plain = unescape(re.sub(r"<[^>]+>", "", text))
        assert len(plain.encode("utf-16-le")) // 2 <= 4096
    assert "".join(pages).count('href="tg://user?id=') == 50


async def test_button_refresh_throttler():
    throttler = ButtonRefreshThrottler(min_interval_sec=0.08)
    calls = 0

    async def fake_edit():
        nonlocal calls
        calls += 1

    # 短时间内连续点击 5 次，只应合并刷新 1 次
    for _ in range(5):
        throttler.schedule_refresh(1, fake_edit)
    await asyncio.sleep(0.15)
    assert calls == 1
    throttler.cancel_all()


async def test_scheduler_restart_recovery(
    stats_repo: StatsRepo, lottery_repo: LotteryRepo
):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    overdue = await lottery_repo.create_lottery(
        chat_id=-1001,
        creator_id=1,
        prize_title="已过期应补开奖",
        draw_mode="time",
        draw_at=(now - timedelta(minutes=5)).isoformat(),
    )
    future = await lottery_repo.create_lottery(
        chat_id=-1001,
        creator_id=1,
        prize_title="未来应挂载定时",
        draw_mode="time",
        draw_at=(now + timedelta(hours=2)).isoformat(),
    )
    await stats_repo.set_chat_schedule(-1001, "daily", hour=22, minute=0)

    drawn_ids: list[int] = []

    async def fake_draw(lid: int):
        drawn_ids.append(lid)
        await lottery_repo.try_mark_drawn(lid)

    async def fake_report(cid: int, period: str):
        pass

    mgr = SchedulerManager(
        stats_repo=stats_repo,
        lottery_repo=lottery_repo,
        on_send_scheduled_report=fake_report,
        on_draw_lottery=fake_draw,
    )
    mgr.start()
    try:
        summary = await mgr.restore_all_jobs(now=now)
        assert summary["wc_schedules_restored"] == 1
        assert summary["lotteries_drawn_immediately"] == 1
        assert summary["lotteries_scheduled"] == 1
        assert drawn_ids == [overdue.id]
        assert mgr.scheduler.get_job(f"lottery_draw:{future.id}") is not None
    finally:
        mgr.shutdown()


def test_parse_roster_input_and_draw_time():
    raw = """
    100001 张三
    100002, 100003，100004
    100005 100006 100007
    100008
    100009 李四
    100010
    100001 重复ID应去重
    bad_line
    """
    entries, invalid = parse_roster_input(raw)
    assert len(entries) == 10
    assert entries[0] == (100001, "张三")
    assert entries[8] == (100009, "李四")
    assert invalid == ["bad_line"]

    tz = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 11, 30, 20, 0, tzinfo=tz)
    tonight = parse_draw_time("22:00", "Asia/Shanghai", now=now)
    assert tonight is not None
    assert tonight.day == 30 and tonight.hour == 22

    tomorrow = parse_draw_time("19:00", "Asia/Shanghai", now=now)
    assert tomorrow is not None
    assert tomorrow.day == 1 and tomorrow.hour == 19


async def test_roster_only_lottery_flow(
    stats_repo: StatsRepo, lottery_repo: LotteryRepo
):
    stats_svc = StatsService(stats_repo, Tokenizer())
    lot_svc = LotteryService(lottery_repo, stats_svc)

    lot = await lottery_repo.create_lottery(
        chat_id=999999,
        creator_id=999999,
        prize_title="指定10人抽奖",
        winner_count=2,
        draw_mode="time",
        draw_at="2026-11-30T22:00:00+08:00",
        req_in_chat=False,
        roster_only=True,
    )
    roster = [(100000 + i, f"成员{i}") for i in range(1, 11)]
    total = await lottery_repo.add_participants_bulk(lot.id, roster)
    assert total == 10

    # 指定名单抽奖禁止外部用户自行点击报名
    join_res = await lot_svc.join_lottery(
        lottery_id=lot.id, user_id=888888, display_name="路人"
    )
    assert join_res.ok is False
    assert "指定名单" in join_res.message

    draw_res = await lot_svc.draw_lottery(lot.id)
    assert draw_res.executed is True
    assert draw_res.total_participants == 10
    assert len(draw_res.winners) == 2
    assert all(100001 <= w.user_id <= 100010 for w in draw_res.winners)

    # 验证私人抽奖卡片标题、时间格式化与中奖者 ID 展示
    drawn_lot = await lottery_repo.get_lottery(lot.id)
    assert drawn_lot is not None
    card_html = lot_svc.format_card_html(drawn_lot, 10, winners=draw_res.winners)
    assert "私人抽奖" in card_html
    assert "2026-11-30 22:00" in card_html
    assert f"<code>{draw_res.winners[0].user_id}</code>" in card_html

    # 验证示例占位 ID 被拦截
    bad_entries, bad_invalid = parse_roster_input("123456789 昵称\n234567890")
    assert bad_entries == []
    assert any("示例" in x for x in bad_invalid)
    assert format_draw_time("2026-11-30T23:03:00+08:00") == "2026-11-30 23:03"
