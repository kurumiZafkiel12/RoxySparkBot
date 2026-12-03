from __future__ import annotations

import html
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bot.db.stats_repo import RankEntry, StatsRepo
from bot.services.tokenizer import Tokenizer

PERIOD_LABELS = {
    "today": "今日",
    "week": "本周",
    "month": "本月",
    "all": "总榜",
}


class StatsService:
    """群发言统计、排行榜格式化、词云数据查询与活跃门槛服务。"""

    def __init__(
        self,
        repo: StatsRepo,
        tokenizer: Tokenizer,
        default_timezone: str = "Asia/Shanghai",
    ) -> None:
        self.repo = repo
        self.tokenizer = tokenizer
        self.default_timezone = default_timezone

    def _get_tz(self, tz_name: str | None = None) -> ZoneInfo:
        try:
            return ZoneInfo(tz_name or self.default_timezone)
        except Exception:
            return ZoneInfo("Asia/Shanghai")

    def get_date_range(
        self,
        period: str,
        now: datetime | None = None,
        tz_name: str | None = None,
    ) -> tuple[str | None, str | None]:
        tz = self._get_tz(tz_name)
        current = now.astimezone(tz) if now else datetime.now(tz)
        today = current.date()

        if period == "today":
            d = today.isoformat()
            return d, d
        if period == "week":
            start = today - timedelta(days=today.weekday())
            return start.isoformat(), today.isoformat()
        if period == "month":
            start = today.replace(day=1)
            return start.isoformat(), today.isoformat()
        # 'all'
        return None, None

    async def record_text_message(
        self,
        *,
        chat_id: int,
        user_id: int,
        display_name: str,
        username: str,
        text: str | None,
        now: datetime | None = None,
    ) -> bool:
        """采集一条群文本消息；只持久化计数与聚合词频，不保存原文。"""
        if not self.tokenizer.is_eligible_message(text):
            return False
        assert text is not None
        tz = self._get_tz()
        current = now.astimezone(tz) if now else datetime.now(tz)
        stat_date = current.date().isoformat()
        extra_stops = await self.repo.list_chat_stopwords(chat_id)
        words = [
            w for w in self.tokenizer.tokenize(text) if w not in extra_stops
        ]
        await self.repo.record_message(
            chat_id=chat_id,
            user_id=user_id,
            display_name=display_name[:64],
            username=username[:64],
            stat_date=stat_date,
            words=words,
        )
        return True

    async def record_group_activity(
        self,
        *,
        chat_id: int,
        user_id: int,
        display_name: str,
        username: str,
        text: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        """采集群内任意非命令发言（含短句、图片、贴纸等）计入活跃榜；词频仅对有效文本分词。"""
        stripped = (text or "").strip()
        if stripped.startswith("/"):
            return False
        tz = self._get_tz()
        current = now.astimezone(tz) if now else datetime.now(tz)
        stat_date = current.date().isoformat()
        words: list[str] = []
        if self.tokenizer.is_eligible_message(stripped):
            extra_stops = await self.repo.list_chat_stopwords(chat_id)
            words = [w for w in self.tokenizer.tokenize(stripped) if w not in extra_stops]
        await self.repo.record_message(
            chat_id=chat_id,
            user_id=user_id,
            display_name=display_name[:64],
            username=username[:64],
            stat_date=stat_date,
            words=words,
        )
        return True

    async def get_ranking(
        self,
        chat_id: int,
        period: str = "today",
        limit: int = 15,
        now: datetime | None = None,
    ) -> tuple[list[RankEntry], int]:
        start_date, end_date = self.get_date_range(period, now=now)
        return await self.repo.get_ranking(chat_id, start_date, end_date, limit=limit)

    async def format_ranking_html(
        self,
        chat_id: int,
        period: str = "today",
        chat_title: str = "",
        limit: int = 15,
        now: datetime | None = None,
    ) -> str:
        label = PERIOD_LABELS.get(period, "今日")
        entries, total = await self.get_ranking(chat_id, period, limit=limit, now=now)
        title_part = f" · {html.escape(chat_title)}" if chat_title else ""
        header = f"📊 <b>{label}发言排行榜</b>{title_part}\n"

        if not entries or total == 0:
            return header + "\n暂无符合统计条件的发言记录，大家快来说话吧 ✨"

        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = [header, f"共统计有效发言 <b>{total}</b> 条：\n"]
        for idx, item in enumerate(entries, start=1):
            prefix = medals.get(idx, f"{idx}.")
            ratio = (item.msg_count / total) * 100
            safe_name = html.escape(item.display_name)
            lines.append(
                f"{prefix} <b>{safe_name}</b> — {item.msg_count} 条 ({ratio:.1f}%)"
            )
        return "\n".join(lines)

    async def get_wordcloud_data(
        self,
        chat_id: int,
        period: str = "today",
        limit: int = 150,
        now: datetime | None = None,
    ) -> tuple[dict[str, int], list[tuple[str, int]], str]:
        label = PERIOD_LABELS.get(period, "今日")
        start_date, end_date = self.get_date_range(period, now=now)
        freqs = await self.repo.get_word_frequencies(
            chat_id, start_date, end_date, limit=limit
        )
        extra_stops = await self.repo.list_chat_stopwords(chat_id)
        if extra_stops:
            freqs = {k: v for k, v in freqs.items() if k not in extra_stops}
        top10 = list(freqs.items())[:10]
        return freqs, top10, label

    @staticmethod
    def format_wordcloud_caption(
        top10: list[tuple[str, int]],
        period_label: str,
        chat_title: str = "",
    ) -> str:
        title_part = f" · {html.escape(chat_title)}" if chat_title else ""
        lines = [f"☁️ <b>{period_label}高频词云</b>{title_part}", "", "🔥 <b>Top 10 热词：</b>"]
        for idx, (word, count) in enumerate(top10, start=1):
            lines.append(f"{idx}. <code>{html.escape(word)}</code> ({count})")
        return "\n".join(lines)

    async def format_wordcloud_report_caption(
        self,
        chat_id: int,
        period: str = "today",
        top_n: int = 10,
        now: datetime | None = None,
        tz_name: str | None = None,
    ) -> str:
        """构建 RoxySparkBot 原创风格的词云 + 活跃榜合并配文（支持今日/本周/本月/总榜）。"""
        tz = self._get_tz(tz_name)
        current = now.astimezone(tz) if now else datetime.now(tz)
        mm_dd = current.strftime("%m-%d")
        hh_mm = current.strftime("%H:%M")

        start_date, end_date = self.get_date_range(period, now=current, tz_name=tz_name)
        user_count, total_msgs = await self.repo.get_period_summary(
            chat_id, start_date, end_date
        )
        entries, _ = await self.repo.get_ranking(
            chat_id, start_date, end_date, limit=top_n
        )

        if period == "week":
            title_line = f"🫧 <b>RoxySparkBot · 本周热词与活跃榜</b>（{start_date} ~ {mm_dd}）"
            scope_note = "周榜每周一 00:00 重算"
            period_word = "本周"
        elif period == "month":
            title_line = f"🫧 <b>RoxySparkBot · 本月热词与活跃榜</b>（{current.strftime('%Y-%m')}）"
            scope_note = "月榜每月 1 日 00:00 重算"
            period_word = "本月"
        elif period == "all":
            title_line = "🫧 <b>RoxySparkBot · 历史总榜与热词</b>"
            scope_note = "统计全周期累计发言与热词"
            period_word = "累计"
        else:
            title_line = f"🫧 <b>RoxySparkBot · 今日热词与活跃榜</b>（{mm_dd}）"
            scope_note = "周榜每周一重算 · 月榜每月 1 日重算"
            period_word = "今日"

        lines = [
            title_line,
            f"⏱ 统计截至 {hh_mm} · {period_word}共 <b>{user_count}</b> 位群友发出 <b>{total_msgs}</b> 条消息",
        ]
        if entries and total_msgs > 0:
            medals = {1: "🥇", 2: "🥈", 3: "🥉"}
            lines.extend(["", f"🏆 <b>{period_word}活跃榜 Top {len(entries)}</b>"])
            for idx, item in enumerate(entries, start=1):
                badge = medals.get(idx, f"{idx}.")
                ratio = (item.msg_count / total_msgs) * 100
                safe_name = html.escape(item.display_name)
                lines.append(
                    f"{badge} <b>{safe_name}</b> · {item.msg_count} 条 ({ratio:.1f}%)"
                )
        else:
            lines.append("\n暂无符合统计条件的发言记录，大家快来说话吧 ✨")
        lines.extend(["", f"✨ <i>{scope_note}</i>"])
        return "\n".join(lines)

    async def get_user_recent_msg_count(
        self,
        chat_id: int,
        user_id: int,
        days: int,
        now: datetime | None = None,
    ) -> int:
        tz = self._get_tz()
        current = now.astimezone(tz) if now else datetime.now(tz)
        today = current.date()
        start = today - timedelta(days=max(0, days - 1))
        return await self.repo.get_user_msg_count(
            chat_id=chat_id,
            user_id=user_id,
            start_date=start.isoformat(),
            end_date=today.isoformat(),
        )

    async def cleanup_expired_words(
        self, retention_days: int = 90, now: datetime | None = None
    ) -> int:
        tz = self._get_tz()
        current = now.astimezone(tz) if now else datetime.now(tz)
        cutoff = (current.date() - timedelta(days=retention_days)).isoformat()
        return await self.repo.cleanup_old_words(cutoff)
