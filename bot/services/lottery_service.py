from __future__ import annotations

import asyncio
import html
import logging
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter

from bot.db.lottery_repo import LotteryRecord, LotteryRepo, ParticipantRecord
from bot.services.stats_service import StatsService

logger = logging.getLogger(__name__)

# (chat_id_or_channel, user_id) -> bool
MemberCheckFn = Callable[[int | str, int], Awaitable[bool]]


@dataclass(frozen=True)
class JoinResult:
    ok: bool
    message: str
    participant_count: int
    should_auto_draw: bool = False


@dataclass(frozen=True)
class DrawResult:
    executed: bool
    lottery: LotteryRecord | None
    winners: list[ParticipantRecord]
    total_participants: int


class ButtonRefreshThrottler:
    """抽奖参与按钮防抖/节流刷新器：每抽奖每 3~5 秒最多编辑一次消息，防止 FloodWait。"""

    def __init__(self, min_interval_sec: float = 3.5) -> None:
        self.min_interval_sec = min_interval_sec
        self._last_edit: dict[int, float] = {}
        self._pending_tasks: dict[int, asyncio.Task] = {}

    def schedule_refresh(
        self,
        lottery_id: int,
        refresh_coro_factory: Callable[[], Awaitable[None]],
    ) -> None:
        existing = self._pending_tasks.get(lottery_id)
        if existing and not existing.done():
            return

        now = time.monotonic()
        elapsed = now - self._last_edit.get(lottery_id, 0.0)
        delay = max(0.0, self.min_interval_sec - elapsed)

        async def _runner() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                try:
                    await refresh_coro_factory()
                    self._last_edit[lottery_id] = time.monotonic()
                except TelegramRetryAfter as exc:
                    wait_sec = max(1.0, float(exc.retry_after) + 0.5)
                    logger.warning(
                        "抽奖 #%s 按钮刷新触发限流，延迟 %.1fs 重试", lottery_id, wait_sec
                    )
                    await asyncio.sleep(wait_sec)
                    try:
                        await refresh_coro_factory()
                        self._last_edit[lottery_id] = time.monotonic()
                    except Exception as inner_exc:
                        logger.debug("抽奖 #%s 重试刷新失败: %s", lottery_id, inner_exc)
                except TelegramBadRequest as exc:
                    if "message is not modified" not in str(exc).lower():
                        logger.warning("抽奖 #%s 按钮刷新失败: %s", lottery_id, exc)
                except Exception as exc:
                    logger.warning("抽奖 #%s 按钮刷新异常: %s", lottery_id, exc)
            finally:
                self._pending_tasks.pop(lottery_id, None)

        self._pending_tasks[lottery_id] = asyncio.create_task(_runner())

    def cancel(self, lottery_id: int) -> None:
        task = self._pending_tasks.pop(lottery_id, None)
        if task and not task.done():
            task.cancel()

    def cancel_all(self) -> None:
        for task in list(self._pending_tasks.values()):
            if not task.done():
                task.cancel()
        self._pending_tasks.clear()


class LotteryService:
    """群抽奖核心业务：门槛校验（联动模块 1）、公平抽签、并发防重入。"""

    def __init__(self, repo: LotteryRepo, stats_service: StatsService) -> None:
        self.repo = repo
        self.stats_service = stats_service
        self._draw_locks: dict[int, asyncio.Lock] = {}
        self._rng = secrets.SystemRandom()

    def _get_lock(self, lottery_id: int) -> asyncio.Lock:
        lock = self._draw_locks.get(lottery_id)
        if lock is None:
            lock = asyncio.Lock()
            self._draw_locks[lottery_id] = lock
        return lock

    async def join_lottery(
        self,
        *,
        lottery_id: int,
        user_id: int,
        display_name: str,
        username: str = "",
        check_member_fn: MemberCheckFn | None = None,
        now: datetime | None = None,
    ) -> JoinResult:
        lottery = await self.repo.get_lottery(lottery_id)
        if not lottery:
            return JoinResult(False, "未找到该抽奖活动。", 0)
        if lottery.status != "active":
            count = await self.repo.get_participant_count(lottery_id)
            return JoinResult(False, "该抽奖已结束或已取消。", count)
        if lottery.roster_only:
            count = await self.repo.get_participant_count(lottery_id)
            return JoinResult(False, "本抽奖为指定名单抽奖，仅限预设名单内的用户参与。", count)
        if is_lottery_due(lottery, now=now):
            count = await self.repo.get_participant_count(lottery_id)
            return JoinResult(False, "报名时间已截止。", count)

        # 1. 活跃门槛校验（联动模块 1 发言统计表，低成本优先）
        if lottery.req_min_msgs > 0:
            recent_msgs = await self.stats_service.get_user_recent_msg_count(
                chat_id=lottery.chat_id,
                user_id=user_id,
                days=lottery.req_min_days,
                now=now,
            )
            if recent_msgs < lottery.req_min_msgs:
                count = await self.repo.get_participant_count(lottery_id)
                return JoinResult(
                    False,
                    f"未达到发言门槛：近 {lottery.req_min_days} 天需在本群发言 ≥ {lottery.req_min_msgs} 条（你当前为 {recent_msgs} 条）。",
                    count,
                )

        # 2. 群成员 / 频道关注校验
        if lottery.req_in_chat and check_member_fn is not None:
            in_chat = await check_member_fn(lottery.chat_id, user_id)
            if not in_chat:
                count = await self.repo.get_participant_count(lottery_id)
                return JoinResult(False, "参与失败：你必须是本群成员。", count)

        if lottery.req_channel_id and check_member_fn is not None:
            in_channel = await check_member_fn(lottery.req_channel_id, user_id)
            if not in_channel:
                count = await self.repo.get_participant_count(lottery_id)
                return JoinResult(
                    False,
                    f"参与失败：请先关注指定频道 {lottery.req_channel_id} 后再点击参与。",
                    count,
                )

        # 3. 写入参与记录（防重复）
        inserted, total = await self.repo.add_participant(
            lottery_id=lottery_id,
            user_id=user_id,
            display_name=display_name[:64],
            username=username[:64],
            now=now,
        )
        if not inserted:
            latest = await self.repo.get_lottery(lottery_id)
            if not latest or latest.status != "active":
                return JoinResult(False, "该抽奖已结束或已取消。", total)
            if is_lottery_due(latest, now=now):
                return JoinResult(False, "报名时间已截止。", total)
            return JoinResult(False, f"你已经参与过啦！（当前共 {total} 人）", total)

        should_auto_draw = (
            lottery.draw_mode == "count"
            and lottery.target_count is not None
            and total >= lottery.target_count
        )
        return JoinResult(
            True,
            f"🎉 参与成功！当前共 {total} 人参与，祝你中奖！",
            total,
            should_auto_draw=should_auto_draw,
        )

    async def draw_lottery(self, lottery_id: int) -> DrawResult:
        """公平开奖（secrets.SystemRandom.sample），带锁与数据库原子防重入。"""
        async with self._get_lock(lottery_id):
            result = await self.repo.draw_if_active(lottery_id, self._rng.sample)
            if result is None:
                return DrawResult(False, None, [], 0)
            lottery, winners, total = result
            return DrawResult(
                executed=True,
                lottery=lottery,
                winners=winners,
                total_participants=total,
            )

    async def cancel_lottery(self, lottery_id: int) -> bool:
        async with self._get_lock(lottery_id):
            return await self.repo.try_cancel(lottery_id)

    def format_card_html(
        self,
        lottery: LotteryRecord,
        participant_count: int,
        winners: list[ParticipantRecord] | None = None,
    ) -> str:
        status_badge = {
            "active": "🟢 进行中",
            "drawn": "🏁 已开奖",
            "cancelled": "⛔ 已取消",
        }.get(lottery.status, lottery.status)

        kind_label = (
            "私人抽奖"
            if lottery.chat_id > 0
            else ("指定名单群抽奖" if lottery.roster_only else "群抽奖")
        )
        lines = [
            f"✨ <b>{kind_label} #{lottery.id}</b> · {status_badge}",
            f"🎁 <b>奖品</b>：{html.escape(lottery.prize_title)}",
        ]
        if lottery.prize_desc:
            lines.append(f"📝 <b>说明</b>：{html.escape(lottery.prize_desc)}")
        lines.append(f"🏆 <b>中奖名额</b>：{lottery.winner_count} 人")

        # 开奖条件
        if lottery.draw_mode == "time" and lottery.draw_at:
            local_time = format_draw_time(lottery.draw_at, self.stats_service.default_timezone)
            draw_desc = f"定时开奖（{local_time}）"
        elif lottery.draw_mode == "count" and lottery.target_count:
            draw_desc = f"满 {lottery.target_count} 人自动开奖"
        elif lottery.chat_id > 0 or lottery.roster_only:
            draw_desc = "由发起人/管理员手动开奖"
        else:
            draw_desc = "由群管理员手动开奖"
        lines.append(f"⏱ <b>开奖方式</b>：{html.escape(draw_desc)}")

        # 参与门槛
        if lottery.roster_only:
            lines.append("🔒 <b>参与方式</b>：指定名单抽奖（仅限预设 TG 用户 ID）")
        else:
            reqs: list[str] = []
            if lottery.req_in_chat:
                reqs.append("本群成员")
            if lottery.req_channel_id:
                reqs.append(f"关注频道 {html.escape(lottery.req_channel_id)}")
            if lottery.req_min_msgs > 0:
                reqs.append(f"近 {lottery.req_min_days} 天本群发言 ≥ {lottery.req_min_msgs} 条")
            req_text = "、".join(reqs) if reqs else "无门槛"
            lines.append(f"🔑 <b>参与门槛</b>：{req_text}")
        lines.append(f"👥 <b>当前参与</b>：{participant_count} 人")

        if lottery.status == "drawn":
            lines.append("")
            if winners:
                lines.append("🎊 <b>中奖名单</b>：")
                for idx, w in enumerate(winners[:15], start=1):
                    lines.append(
                        f'{idx}. <a href="tg://user?id={w.user_id}">{html.escape(w.display_name)}</a> (<code>{w.user_id}</code>)'
                    )
                if len(winners) > 15:
                    lines.append(f"其余 {len(winners) - 15} 位中奖者见开奖公告。")
            else:
                lines.append("😢 本次抽奖无人参与，流拍。")

        return "\n".join(lines)

    @staticmethod
    def format_announcement_pages(
        lottery: LotteryRecord,
        winners: list[ParticipantRecord],
        total_participants: int,
    ) -> list[str]:
        kind_label = "私人抽奖" if lottery.chat_id > 0 else "群抽奖"
        lines = [
            f"✨ <b>魔力汇聚！{kind_label} #{lottery.id} 开奖啦！</b>",
            f"🎁 <b>奖品</b>：{html.escape(lottery.prize_title)}",
            f"👥 <b>总参与人数</b>：{total_participants} 人",
            "",
        ]
        if not winners:
            lines.append("😢 本次抽奖无人参与，自动结束。")
            return ["\n".join(lines)]

        page_size = 20
        pages = []
        for start in range(0, len(winners), page_size):
            page = lines.copy() if start == 0 else [f"🎉 <b>抽奖 #{lottery.id} 中奖名单（续）</b>"]
            if start == 0:
                page.append("🎉 <b>恭喜以下中奖者</b>：")
            for idx, winner in enumerate(winners[start : start + page_size], start=start + 1):
                page.append(
                    f'{idx}. <a href="tg://user?id={winner.user_id}">'
                    f'{html.escape(winner.display_name)}</a> (<code>{winner.user_id}</code>)'
                )
            if start + page_size >= len(winners):
                page.append(
                    "\n请根据以上中奖名单私聊通知对应用户领奖 ✨"
                    if lottery.chat_id > 0
                    else "\n请中奖同学留意私聊通知或联系群管理员领奖 ✨"
                )
            pages.append("\n".join(page))
        return pages


def is_lottery_due(lottery: LotteryRecord, now: datetime | None = None) -> bool:
    if lottery.draw_mode != "time" or not lottery.draw_at:
        return False
    current = now or datetime.now(timezone.utc)
    try:
        target = datetime.fromisoformat(lottery.draw_at)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return target <= current
    except Exception:
        return False


def parse_draw_time(
    raw: str,
    tz_name: str = "Asia/Shanghai",
    now: datetime | None = None,
) -> datetime | None:
    """解析开奖时间：支持 30m/2h/1d、HH:MM（今/明日最近时刻）、YYYY-MM-DD HH:MM。"""
    text = raw.strip()
    if not text:
        return None
    tz = ZoneInfo(tz_name)
    current = now.astimezone(tz) if now else datetime.now(tz)
    lower = text.lower()

    try:
        if lower.endswith("m") and lower[:-1].isdigit():
            dt = current + timedelta(minutes=int(lower[:-1]))
        elif lower.endswith("h") and lower[:-1].isdigit():
            dt = current + timedelta(hours=int(lower[:-1]))
        elif lower.endswith("d") and lower[:-1].isdigit():
            dt = current + timedelta(days=int(lower[:-1]))
        elif re.fullmatch(r"\d{1,2}:\d{2}", text):
            hour, minute = (int(x) for x in text.split(":", 1))
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                return None
            dt = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if dt <= current + timedelta(seconds=30):
                dt = dt + timedelta(days=1)
        else:
            dt = datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    except (ValueError, OverflowError):
        return None

    if dt <= current + timedelta(seconds=30):
        return None
    return dt


SAMPLE_PLACEHOLDER_IDS = {123456789, 234567890, 345678901}


def format_draw_time(draw_at: str | None, tz_name: str = "Asia/Shanghai") -> str:
    if not draw_at:
        return "未知时间"
    try:
        dt = datetime.fromisoformat(draw_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone(ZoneInfo(tz_name))
        return local_dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(draw_at)


def parse_roster_input(raw: str) -> tuple[list[tuple[int, str]], list[str]]:
    """
    解析指定名单输入，支持：
    - 每行一个 TG 用户 ID（如 `512345678`）
    - 每行 `ID 备注名`（如 `512345678 张三`）
    - 逗号 / 中文逗号 / 分号 / 空格分隔的多个纯数字 ID
    返回 (去重后的 [(user_id, display_name)], 无法解析的片段列表)。
    """
    seen: set[int] = set()
    entries: list[tuple[int, str]] = []
    invalid: list[str] = []

    def _try_add(uid_str: str, name: str, raw_tok: str) -> None:
        uid = int(uid_str)
        if uid in SAMPLE_PLACEHOLDER_IDS:
            invalid.append(f"示例ID({uid})")
            return
        if not (10000 <= uid <= 999999999999):
            invalid.append(raw_tok)
            return
        if uid not in seen:
            seen.add(uid)
            entries.append((uid, name[:48] if name else f"ID:{uid}"))

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        tokens = [t.strip() for t in re.split(r"[,，;；]+", line) if t.strip()]
        if len(tokens) == 1:
            sub_parts = tokens[0].split()
            if sub_parts and all(p.isdigit() for p in sub_parts):
                for p in sub_parts:
                    _try_add(p, f"ID:{p}", p)
                continue
        for tok in tokens:
            sub = tok.split(maxsplit=1)
            if sub and sub[0].isdigit():
                name = sub[1].strip() if len(sub) > 1 else f"ID:{sub[0]}"
                _try_add(sub[0], name, tok)
            else:
                invalid.append(tok)

    return entries, invalid
