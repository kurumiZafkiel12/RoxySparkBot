from __future__ import annotations

import gc
import warnings
from unittest.mock import AsyncMock

from bot.db import AcgRepo, AcgSubscription, Database, LotteryRepo, StatsRepo
from bot.handlers.acg import (
    build_acg_config_keyboard,
    build_acg_view_keyboard,
    format_acg_schedule_status,
)
from bot.scheduler import SchedulerManager
from bot.services.acg_service import (
    AcgItem,
    AcgService,
    parse_bangumi_calendar,
    parse_bangumi_manga_search,
    parse_epic_free_games,
    parse_jikan_top_manga,
    parse_steam_specials,
)


def test_acg_parsers():
    bgm_cal = [
        {
            "weekday": {"id": 4, "cn": "星期四"},
            "items": [
                {"id": 101, "name": "B", "name_cn": "无职转生", "rating": {"score": 8.6}},
                {"id": 102, "name": "A", "name_cn": "葬送的芙莉莲", "rating": {"score": 9.2}},
            ],
        }
    ]
    anime = parse_bangumi_calendar(bgm_cal, weekday_iso=4, limit=5)
    assert len(anime) == 2
    assert anime[0].title == "葬送的芙莉莲"
    assert "9.2" in anime[0].meta

    bgm_manga = {
        "data": [
            {"id": 199, "name": "设定集", "platform": "画集", "series": True},
            {"id": 200, "name": "剑风传奇第一卷", "platform": "漫画", "series": False},
            {"id": 201, "name_cn": "剑风传奇", "platform": "漫画", "series": True,
             "rating": {"score": 9.3, "rank": 1}},
        ]
    }
    manga = parse_bangumi_manga_search(bgm_manga)
    assert len(manga) == 1
    assert manga[0].title == "剑风传奇"
    assert manga[0].url == "https://bgm.tv/subject/201"
    assert "排名 #1" in manga[0].meta

    jikan = {
        "data": [
            {
                "title": "One Piece",
                "title_japanese": "ワンピース",
                "url": "https://myanimelist.net/manga/13",
                "score": 9.2,
            }
        ]
    }
    j_items = parse_jikan_top_manga(jikan)
    assert len(j_items) == 1 and j_items[0].title == "ワンピース"

    epic = {
        "data": {
            "Catalog": {
                "searchStore": {
                    "elements": [
                        {
                            "title": "Celeste",
                            "price": {"totalPrice": {"discountPrice": 0}},
                            "promotions": {"promotionalOffers": [{"promotionalOffers": []}]},
                            "catalogNs": {"mappings": [{"pageSlug": "celeste"}]},
                        },
                        {
                            "title": "Paid Game",
                            "price": {"totalPrice": {"discountPrice": 1990}},
                            "promotions": {"promotionalOffers": [{"promotionalOffers": []}]},
                        },
                    ]
                }
            }
        }
    }
    e_items = parse_epic_free_games(epic)
    assert len(e_items) == 1
    assert e_items[0].title == "Celeste"
    assert "celeste" in e_items[0].url

    steam = {
        "specials": {
            "items": [
                {"id": 1245620, "name": "艾尔登法环", "discount_percent": 40, "final_price": 17880}
            ]
        }
    }
    s_items = parse_steam_specials(steam)
    assert len(s_items) == 1
    assert s_items[0].title == "艾尔登法环"
    assert "-40%" in s_items[0].meta


async def test_acg_digest_only_fetches_selected_categories(monkeypatch):
    service = AcgService()
    anime = AsyncMock(return_value=[AcgItem("测试新番", "")])
    manga = AsyncMock()
    games = AsyncMock()
    monkeypatch.setattr(service, "fetch_anime", anime)
    monkeypatch.setattr(service, "fetch_manga", manga)
    monkeypatch.setattr(service, "fetch_games", games)

    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always", RuntimeWarning)
        digest = await service.build_digest_html(["anime"])
        gc.collect()
    assert "测试新番" in digest
    anime.assert_awaited_once()
    manga.assert_not_called()
    games.assert_not_called()
    assert not observed


async def test_acg_repo_and_scheduler_restore(
    db: Database, stats_repo: StatsRepo, lottery_repo: LotteryRepo
):
    acg_repo = AcgRepo(db)
    default_sub = await acg_repo.get_subscription(-10055)
    assert default_sub.schedule_type == "off"
    assert default_sub.enabled_categories == ["anime", "manga", "game"]

    saved = await acg_repo.save_subscription(
        AcgSubscription(
            chat_id=-10055,
            cat_anime=True,
            cat_manga=False,
            cat_game=True,
            schedule_type="daily",
            hour=12,
            minute=0,
        )
    )
    assert saved.enabled_categories == ["anime", "game"]
    assert format_acg_schedule_status(saved) == "每日 12:00"

    view_kb = build_acg_view_keyboard("game")
    assert any("• 🎮 游戏 •" == b.text for b in view_kb.inline_keyboard[0])

    cfg_kb = build_acg_config_keyboard(saved)
    cfg_texts = [b.text for row in cfg_kb.inline_keyboard for b in row]
    assert "✅ 动漫" in cfg_texts and "⬜ 漫画" in cfg_texts and "✅ 游戏" in cfg_texts
    assert "✅ ⭐ 每日 12:00" in cfg_texts

    async def noop(*args, **kwargs):
        pass

    mgr = SchedulerManager(
        stats_repo=stats_repo,
        lottery_repo=lottery_repo,
        acg_repo=acg_repo,
        on_send_scheduled_report=noop,
        on_draw_lottery=noop,
        on_send_acg_digest=noop,
    )
    mgr.start()
    try:
        summary = await mgr.restore_all_jobs()
        assert summary["acg_schedules_restored"] == 1
        assert mgr.scheduler.get_job("acg_push:-10055") is not None
    finally:
        mgr.shutdown()
