from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from bot.db.acg_repo import AcgRepo, AcgSubscription
from bot.db.lottery_repo import LotteryRecord, LotteryRepo
from bot.db.stats_repo import ChatSchedule, StatsRepo
from bot.services.lottery_service import is_lottery_due

logger = logging.getLogger(__name__)


class SchedulerManager:
    """APScheduler 定时任务管理器：负责词云定时播报、抽奖定时开奖与重启后自动恢复。"""

    def __init__(
        self,
        *,
        stats_repo: StatsRepo,
        lottery_repo: LotteryRepo,
        on_send_scheduled_report: Callable[[int, str], Awaitable[None]],
        on_draw_lottery: Callable[[int], Awaitable[None]],
        on_cleanup_words: Callable[[], Awaitable[None]] | None = None,
        acg_repo: AcgRepo | None = None,
        on_send_acg_digest: Callable[[int], Awaitable[None]] | None = None,
        default_timezone: str = "Asia/Shanghai",
    ) -> None:
        self.stats_repo = stats_repo
        self.lottery_repo = lottery_repo
        self.acg_repo = acg_repo
        self.on_send_scheduled_report = on_send_scheduled_report
        self.on_draw_lottery = on_draw_lottery
        self.on_cleanup_words = on_cleanup_words
        self.on_send_acg_digest = on_send_acg_digest
        self.default_timezone = default_timezone
        self.scheduler = AsyncIOScheduler(timezone=ZoneInfo(default_timezone))

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
        if self.on_cleanup_words is not None:
            self.scheduler.add_job(
                self.on_cleanup_words,
                trigger=CronTrigger(hour=4, minute=15, timezone=ZoneInfo(self.default_timezone)),
                id="daily_word_cleanup",
                replace_existing=True,
                misfire_grace_time=3600,
            )

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    @staticmethod
    def _wc_job_id(chat_id: int) -> str:
        return f"wc_report:{chat_id}"

    @staticmethod
    def _lottery_job_id(lottery_id: int) -> str:
        return f"lottery_draw:{lottery_id}"

    @staticmethod
    def _acg_job_id(chat_id: int) -> str:
        return f"acg_push:{chat_id}"

    def sync_acg_job(self, sub: AcgSubscription) -> None:
        job_id = self._acg_job_id(sub.chat_id)
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)

        if (
            self.on_send_acg_digest is None
            or sub.schedule_type == "off"
            or not sub.enabled_categories
        ):
            return

        try:
            tz = ZoneInfo(sub.timezone)
        except Exception:
            tz = ZoneInfo(self.default_timezone)

        if sub.schedule_type == "daily":
            trigger = CronTrigger(hour=sub.hour, minute=sub.minute, timezone=tz)
        elif sub.schedule_type == "interval":
            hours = max(1, min(24, int(sub.hour or 6)))
            trigger = IntervalTrigger(hours=hours, timezone=tz)
        else:
            return

        self.scheduler.add_job(
            self.on_send_acg_digest,
            trigger=trigger,
            args=[sub.chat_id],
            id=job_id,
            replace_existing=True,
            misfire_grace_time=1800,
        )
        logger.info("已同步群/私聊 %s 漫游速报定时任务: %s", sub.chat_id, sub.schedule_type)

    def sync_chat_wordcloud_job(self, sched: ChatSchedule) -> None:
        job_id = self._wc_job_id(sched.chat_id)
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)

        if sched.schedule_type == "off":
            return

        try:
            tz = ZoneInfo(sched.timezone)
        except Exception:
            tz = ZoneInfo(self.default_timezone)

        if sched.schedule_type == "daily":
            trigger = CronTrigger(hour=sched.hour, minute=sched.minute, timezone=tz)
            period = "today"
        elif sched.schedule_type == "weekly":
            trigger = CronTrigger(
                day_of_week=sched.weekday,
                hour=sched.hour,
                minute=sched.minute,
                timezone=tz,
            )
            period = "week"
        elif sched.schedule_type == "interval":
            hours = max(1, min(24, int(sched.hour or 6)))
            trigger = IntervalTrigger(hours=hours, timezone=tz)
            period = "today"
        else:
            return

        self.scheduler.add_job(
            self.on_send_scheduled_report,
            trigger=trigger,
            args=[sched.chat_id, period],
            id=job_id,
            replace_existing=True,
            misfire_grace_time=1800,
        )
        logger.info("已同步群 %s 词云定时任务: %s", sched.chat_id, sched.schedule_type)

    def schedule_lottery_draw(self, lottery: LotteryRecord) -> None:
        if lottery.draw_mode != "time" or not lottery.draw_at:
            return
        try:
            run_date = datetime.fromisoformat(lottery.draw_at)
            if run_date.tzinfo is None:
                run_date = run_date.replace(tzinfo=timezone.utc)
        except Exception as exc:
            logger.error("抽奖 #%s 开奖时间解析失败: %s", lottery.id, exc)
            return

        self.scheduler.add_job(
            self.on_draw_lottery,
            trigger=DateTrigger(run_date=run_date),
            args=[lottery.id],
            id=self._lottery_job_id(lottery.id),
            replace_existing=True,
            misfire_grace_time=3600,
        )
        logger.info("已挂载抽奖 #%s 定时开奖: %s", lottery.id, run_date.isoformat())

    def cancel_lottery_job(self, lottery_id: int) -> None:
        job_id = self._lottery_job_id(lottery_id)
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)

    async def restore_all_jobs(self, now: datetime | None = None) -> dict[str, int]:
        """启动恢复：重新挂载词云定时任务 + 扫描未开奖抽奖（过期/满员立即补开奖）。"""
        current = now or datetime.now(timezone.utc)
        summary = {
            "wc_schedules_restored": 0,
            "acg_schedules_restored": 0,
            "lotteries_scheduled": 0,
            "lotteries_drawn_immediately": 0,
        }

        for sched in await self.stats_repo.list_active_schedules():
            self.sync_chat_wordcloud_job(sched)
            summary["wc_schedules_restored"] += 1

        if self.acg_repo is not None and self.on_send_acg_digest is not None:
            for sub in await self.acg_repo.list_active_subscriptions():
                self.sync_acg_job(sub)
                summary["acg_schedules_restored"] += 1

        active_lotteries = await self.lottery_repo.list_active_lotteries()
        for lot in active_lotteries:
            if lot.draw_mode == "time" and lot.draw_at:
                if is_lottery_due(lot, now=current):
                    logger.info("检测到过期未开奖抽奖 #%s，立即执行补开奖", lot.id)
                    await self.on_draw_lottery(lot.id)
                    summary["lotteries_drawn_immediately"] += 1
                else:
                    self.schedule_lottery_draw(lot)
                    summary["lotteries_scheduled"] += 1
            elif lot.draw_mode == "count" and lot.target_count:
                cnt = await self.lottery_repo.get_participant_count(lot.id)
                if cnt >= lot.target_count:
                    logger.info("检测到满员未开奖抽奖 #%s，立即执行补开奖", lot.id)
                    await self.on_draw_lottery(lot.id)
                    summary["lotteries_drawn_immediately"] += 1

        return summary
