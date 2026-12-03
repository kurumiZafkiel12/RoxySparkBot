from __future__ import annotations

import asyncio
import html
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

logger = logging.getLogger(__name__)

ACG_CATEGORY_LABELS = {
    "anime": "📺 动漫新番",
    "manga": "📚 热门漫画",
    "game": "🎮 游戏特惠与喜加一",
}

_USER_AGENT = "RoxySparkBot/0.0.4 (https://github.com/kurumiZafkiel12/RoxySparkBot)"
_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=10, connect=5)


@dataclass(frozen=True)
class AcgItem:
    title: str
    url: str
    meta: str = ""


def parse_bangumi_calendar(
    data: Any, *, weekday_iso: int, limit: int = 6
) -> list[AcgItem]:
    """解析 Bangumi 每日放送 JSON（weekday_iso: 1=周一..7=周日）。"""
    if not isinstance(data, list):
        return []
    day_bucket: dict[str, Any] | None = None
    for entry in data:
        if not isinstance(entry, dict):
            continue
        wd = entry.get("weekday") or {}
        if int(wd.get("id") or 0) == weekday_iso:
            day_bucket = entry
            break
    if not day_bucket:
        return []

    raw_items = day_bucket.get("items") or []
    ranked: list[tuple[float, AcgItem]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("name_cn") or raw.get("name") or "").strip()
        if not title:
            continue
        sid = raw.get("id")
        url = str(raw.get("url") or (f"https://bgm.tv/subject/{sid}" if sid else ""))
        rating = raw.get("rating") or {}
        score = float(rating.get("score") or 0.0)
        meta = f"⭐ {score:.1f}" if score > 0 else "今日更新"
        ranked.append((score, AcgItem(title=title, url=url, meta=meta)))

    ranked.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in ranked[:limit]]


def parse_bangumi_manga_search(data: Any, *, limit: int = 6) -> list[AcgItem]:
    """解析 Bangumi v0 漫画系列榜。"""
    if not isinstance(data, dict):
        return []
    raw_items = data.get("data") or []
    items: list[AcgItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        if raw.get("series") is False or raw.get("platform") not in (None, "", "漫画"):
            continue
        title = str(raw.get("name_cn") or raw.get("name") or "").strip()
        if not title:
            continue
        sid = raw.get("id")
        url = f"https://bgm.tv/subject/{sid}" if sid else ""
        rating = raw.get("rating") or {}
        score = float(raw.get("score") or rating.get("score") or 0.0)
        rank = raw.get("rank") or rating.get("rank")
        parts = []
        if score > 0:
            parts.append(f"⭐ {score:.1f}")
        if rank:
            parts.append(f"排名 #{rank}")
        items.append(AcgItem(title=title, url=url, meta=" · ".join(parts)))
        if len(items) >= limit:
            break
    return items


def parse_jikan_top_manga(data: Any, *, limit: int = 6) -> list[AcgItem]:
    """解析 Jikan v4 Top Publishing Manga 备用结果。"""
    if not isinstance(data, dict):
        return []
    raw_items = data.get("data") or []
    items: list[AcgItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title_japanese") or raw.get("title") or "").strip()
        if not title:
            continue
        url = str(raw.get("url") or "")
        score = raw.get("score")
        meta = f"⭐ {float(score):.1f}" if score else "连载中"
        items.append(AcgItem(title=title, url=url, meta=meta))
        if len(items) >= limit:
            break
    return items


def parse_epic_free_games(data: Any, *, limit: int = 3) -> list[AcgItem]:
    """解析 Epic Games 本周限免喜加一 JSON。"""
    if not isinstance(data, dict):
        return []
    elements = (
        ((data.get("data") or {}).get("Catalog") or {})
        .get("searchStore", {})
        .get("elements")
        or []
    )
    items: list[AcgItem] = []
    for elem in elements:
        if not isinstance(elem, dict):
            continue
        title = str(elem.get("title") or "").strip()
        if not title:
            continue
        price = (elem.get("price") or {}).get("totalPrice") or {}
        promos = (elem.get("promotions") or {}).get("promotionalOffers") or []
        if int(price.get("discountPrice", -1)) != 0 or not promos:
            continue
        slug = ""
        mappings = (elem.get("catalogNs") or {}).get("mappings") or []
        if mappings and isinstance(mappings[0], dict):
            slug = str(mappings[0].get("pageSlug") or "")
        if not slug:
            slug = str(elem.get("productSlug") or elem.get("urlSlug") or "")
        url = (
            f"https://store.epicgames.com/zh-CN/p/{slug.strip('/')}"
            if slug
            else "https://store.epicgames.com/zh-CN/free-games"
        )
        items.append(AcgItem(title=title, url=url, meta="🎁 Epic 限免喜加一"))
        if len(items) >= limit:
            break
    return items


def parse_steam_specials(data: Any, *, limit: int = 5) -> list[AcgItem]:
    """解析 Steam 官方中文特惠 JSON。"""
    if not isinstance(data, dict):
        return []
    raw_items = (data.get("specials") or {}).get("items") or []
    seen_ids: set[int] = set()
    items: list[AcgItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        app_id = int(raw.get("id") or 0)
        name = str(raw.get("name") or "").strip()
        if not name or (app_id and app_id in seen_ids):
            continue
        if app_id:
            seen_ids.add(app_id)
        discount = int(raw.get("discount_percent") or 0)
        final_price = int(raw.get("final_price") or 0)
        price_str = f"¥{final_price / 100:.0f}" if final_price > 0 else "免费"
        meta = f"Steam -{discount}% · {price_str}" if discount > 0 else f"Steam {price_str}"
        url = (
            f"https://store.steampowered.com/app/{app_id}/"
            if app_id
            else "https://store.steampowered.com/specials/"
        )
        items.append(AcgItem(title=name, url=url, meta=meta))
        if len(items) >= limit:
            break
    return items


class AcgService:
    """动漫 / 漫画 / 游戏速报抓取与格式化服务（带 15 分钟内存缓存与单源隔离）。"""

    def __init__(
        self,
        *,
        default_timezone: str = "Asia/Shanghai",
        cache_ttl_sec: int = 900,
    ) -> None:
        self.default_timezone = default_timezone
        self.cache_ttl_sec = cache_ttl_sec
        self._cache: dict[str, tuple[float, list[AcgItem]]] = {}

    def _get_cached(self, key: str) -> list[AcgItem] | None:
        hit = self._cache.get(key)
        if not hit:
            return None
        ts, items = hit
        if time.monotonic() - ts <= self.cache_ttl_sec:
            return items
        return None

    def _set_cache(self, key: str, items: list[AcgItem]) -> None:
        if items:
            self._cache[key] = (time.monotonic(), items)

    async def fetch_anime(self, now: datetime | None = None) -> list[AcgItem]:
        tz = ZoneInfo(self.default_timezone)
        current = now.astimezone(tz) if now else datetime.now(tz)
        wd = current.isoweekday()
        cache_key = f"anime:{wd}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached

        try:
            async with aiohttp.ClientSession(
                timeout=_HTTP_TIMEOUT, headers={"User-Agent": _USER_AGENT}
            ) as session:
                async with session.get("https://api.bgm.tv/calendar") as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        items = parse_bangumi_calendar(data, weekday_iso=wd, limit=6)
                        self._set_cache(cache_key, items)
                        return items
        except Exception as exc:
            logger.warning("拉取 Bangumi 每日放送失败: %s", exc)
        return []

    async def fetch_manga(self) -> list[AcgItem]:
        cached = self._get_cached("manga")
        if cached is not None:
            return cached

        async with aiohttp.ClientSession(
            timeout=_HTTP_TIMEOUT, headers={"User-Agent": _USER_AGENT}
        ) as session:
            # 优先使用 Bangumi 中文漫画榜
            try:
                async with session.get(
                    "https://api.bgm.tv/v0/subjects",
                    params={"type": 1, "cat": 1001, "series": "true", "sort": "rank", "limit": 8},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        items = parse_bangumi_manga_search(data, limit=6)
                        if items:
                            self._set_cache("manga", items)
                            return items
            except Exception as exc:
                logger.debug("Bangumi 漫画榜拉取失败，尝试备用源: %s", exc)

            # 备用源：Jikan v4 连载热门漫画
            try:
                async with session.get(
                    "https://api.jikan.moe/v4/top/manga?filter=publishing&limit=6"
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        items = parse_jikan_top_manga(data, limit=6)
                        if items:
                            self._set_cache("manga", items)
                            return items
            except Exception as exc:
                logger.warning("拉取漫画榜单失败: %s", exc)
        return []

    async def fetch_games(self) -> list[AcgItem]:
        cached = self._get_cached("game")
        if cached is not None:
            return cached

        epic_items: list[AcgItem] = []
        steam_items: list[AcgItem] = []

        async with aiohttp.ClientSession(
            timeout=_HTTP_TIMEOUT, headers={"User-Agent": _USER_AGENT}
        ) as session:
            async def _get_epic() -> None:
                nonlocal epic_items
                try:
                    url = (
                        "https://store-site-backend-static.ak.epicgames.com/"
                        "freeGamesPromotions?locale=zh-CN&country=CN&allowCountries=CN"
                    )
                    async with session.get(url) as resp:
                        if resp.status == 200:
                            epic_items = parse_epic_free_games(await resp.json(), limit=3)
                except Exception as exc:
                    logger.debug("Epic 限免拉取失败: %s", exc)

            async def _get_steam() -> None:
                nonlocal steam_items
                try:
                    url = "https://store.steampowered.com/api/featuredcategories?l=schinese&cc=cn"
                    async with session.get(url) as resp:
                        if resp.status == 200:
                            steam_items = parse_steam_specials(await resp.json(), limit=5)
                except Exception as exc:
                    logger.debug("Steam 特惠拉取失败: %s", exc)

            await asyncio.gather(_get_epic(), _get_steam())

        combined = epic_items + steam_items[: max(3, 6 - len(epic_items))]
        self._set_cache("game", combined)
        return combined

    async def build_category_html(
        self, category: str, *, now: datetime | None = None
    ) -> str:
        """生成单分类漫游速报 HTML。"""
        tz = ZoneInfo(self.default_timezone)
        current = now.astimezone(tz) if now else datetime.now(tz)
        date_str = current.strftime("%m-%d")

        if category == "anime":
            items = await self.fetch_anime(now=current)
            header = f"📺 <b>RoxySparkBot · 今日新番放送</b>（{date_str}）"
            source = "数据源：Bangumi 每日放送"
        elif category == "manga":
            items = await self.fetch_manga()
            header = f"📚 <b>RoxySparkBot · 热门漫画精选</b>（{date_str}）"
            source = "数据源：Bangumi / MAL 漫画榜"
        else:
            items = await self.fetch_games()
            header = f"🎮 <b>RoxySparkBot · 游戏特惠与喜加一</b>（{date_str}）"
            source = "数据源：Epic 限免 & Steam 中文特惠"

        if not items:
            return (
                f"{header}\n\n"
                "⚠️ 暂时未能获取到最新内容（上游接口波动），请稍后点击刷新重试。"
            )

        lines = [header, ""]
        for idx, item in enumerate(items, start=1):
            safe_title = html.escape(item.title)
            link = (
                f'<a href="{html.escape(item.url, quote=True)}">{safe_title}</a>'
                if item.url
                else f"<b>{safe_title}</b>"
            )
            suffix = f"  <code>{html.escape(item.meta)}</code>" if item.meta else ""
            lines.append(f"{idx}. {link}{suffix}")
        lines.extend(["", f"✨ <i>{source}</i>"])
        return "\n".join(lines)

    async def build_digest_html(
        self, categories: list[str], *, now: datetime | None = None
    ) -> str | None:
        """生成定时推送的多分类综合漫游速报 HTML（全部源失败则返回 None 避免空推送）。"""
        if not categories:
            return None
        tz = ZoneInfo(self.default_timezone)
        current = now.astimezone(tz) if now else datetime.now(tz)
        date_str = current.strftime("%m-%d %H:%M")

        sections: list[str] = []
        fetchers = {
            "anime": partial(self.fetch_anime, now=current),
            "manga": self.fetch_manga,
            "game": self.fetch_games,
        }
        chosen = [c for c in ("anime", "manga", "game") if c in categories]
        results = await asyncio.gather(*(fetchers[c]() for c in chosen))

        for cat, items in zip(chosen, results):
            if not items:
                continue
            label = ACG_CATEGORY_LABELS[cat]
            block = [f"<b>{label}</b>"]
            for item in items[:4]:
                safe_title = html.escape(item.title)
                link = (
                    f'<a href="{html.escape(item.url, quote=True)}">{safe_title}</a>'
                    if item.url
                    else safe_title
                )
                suffix = f"（{html.escape(item.meta)}）" if item.meta else ""
                block.append(f"• {link}{suffix}")
            sections.append("\n".join(block))

        if not sections:
            return None

        header = f"🫧 <b>RoxySparkBot · 漫游速报</b>（{date_str}）"
        footer = "💡 <i>发 /acg 可随时切换动漫、漫画、游戏或调整推送时间</i>"
        return header + "\n\n" + "\n\n".join(sections) + "\n\n" + footer
