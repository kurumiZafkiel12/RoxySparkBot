from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.types import Message, Update

from bot.db import StatsRepo
from bot.handlers.collector import GroupActivityMiddleware, create_collector_router
from bot.services.quote_buffer import QuoteMessageBuffer
from bot.services.stats_service import StatsService
from bot.services.tokenizer import Tokenizer


async def test_group_activity_counts_user_messages_before_routing(stats_repo: StatsRepo):
    service = StatsService(stats_repo, Tokenizer(), default_timezone="Asia/Shanghai")
    dispatcher = Dispatcher()
    dispatcher.message.outer_middleware(GroupActivityMiddleware(service))
    wizard = Router()
    handled = []

    @wizard.message(F.text == "爆裂魔法向导")
    async def receive_wizard_input(message: Message) -> None:
        handled.append(message.message_id)

    dispatcher.include_router(wizard)
    dispatcher.include_router(create_collector_router(QuoteMessageBuffer()))

    chat_id = -100123
    user_id = 123
    sent_at = datetime(2026, 11, 29, 15, 59, tzinfo=timezone.utc)
    group = {"id": chat_id, "type": "supergroup", "title": "Test group"}
    user = {"id": user_id, "is_bot": False, "first_name": "Roxy"}
    second_user = {"id": 456, "is_bot": False, "first_name": "Sylphie"}
    file = {"file_id": "file", "file_unique_id": "unique"}
    poll = {
        "id": "poll", "question": "午饭吃什么",
        "options": [
            {"persistent_id": "1", "text": "米饭", "voter_count": 0},
            {"persistent_id": "2", "text": "面条", "voter_count": 0},
        ],
        "total_voter_count": 0, "is_closed": False, "is_anonymous": True,
        "type": "regular", "allows_multiple_answers": False,
        "allows_revoting": False, "members_only": False,
    }
    updates = [
        ("message", {"text": "爆裂魔法向导"}),
        ("message", {"text": "好"}),
        ("message", {"document": file}),
        ("message", {"audio": {**file, "duration": 1}}),
        ("message", {"video_note": {**file, "length": 32, "duration": 1}}),
        ("message", {"dice": {"emoji": "🎲", "value": 1}}),
        ("message", {"location": {"latitude": 0, "longitude": 0}}),
        ("message", {"poll": poll, "from": second_user}),
        ("message", {"text": "/rank"}),
        ("message", {"new_chat_members": [user]}),
        ("message", {"text": "来自频道", "sender_chat": group}),
        ("message", {"text": "来自 Bot", "from": {**user, "is_bot": True}}),
        ("message", {"text": "私聊", "chat": {"id": user_id, "type": "private"}}),
        ("edited_message", {"text": "修改后的发言"}),
    ]
    async with Bot("123:TEST").context() as bot:
        for update_id, (event, payload) in enumerate(updates, start=1):
            message = {
                "message_id": update_id,
                "date": sent_at.timestamp(),
                "chat": group,
                "from": user,
                **payload,
            }
            await dispatcher.feed_update(
                bot, Update.model_validate({"update_id": update_id, event: message})
            )

    assert handled == [1]
    assert await stats_repo.get_period_summary(chat_id) == (2, 8)
    assert await stats_repo.get_period_summary(user_id) == (0, 0)
    entries, total = await service.get_ranking(chat_id, "today", now=sent_at)
    assert total == 8
    assert [(entry.user_id, entry.msg_count) for entry in entries] == [(user_id, 7), (456, 1)]
    _, next_day_total = await service.get_ranking(
        chat_id, "today", now=sent_at + timedelta(minutes=2)
    )
    assert next_day_total == 0
    freqs, _, _ = await service.get_wordcloud_data(chat_id, "today", now=sent_at)
    assert freqs["向导"] == 1
