from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass

MAX_QUOTE_TEXT_LEN = 500
MAX_REPLY_PREVIEW_LEN = 80


@dataclass(frozen=True)
class BufferedMessage:
    message_id: int
    user_id: int
    display_name: str
    text: str
    reply_author: str = ""
    reply_text: str = ""
    photo_file_id: str | None = None
    message_thread_id: int | None = None


class QuoteMessageBuffer:
    """极轻量纯内存环形消息缓冲（绝不落盘），用于支撑 /q 2~5 连续多条合并。"""

    def __init__(self, max_chats: int = 500, maxlen_per_chat: int = 200) -> None:
        self.max_chats = max_chats
        self.maxlen_per_chat = maxlen_per_chat
        self._chats: OrderedDict[int, deque[BufferedMessage]] = OrderedDict()

    def push(self, chat_id: int, item: BufferedMessage) -> None:
        buf = self._chats.get(chat_id)
        if buf is None:
            buf = deque(maxlen=self.maxlen_per_chat)
            self._chats[chat_id] = buf
        else:
            self._chats.move_to_end(chat_id)
        buf.append(item)

        while len(self._chats) > self.max_chats:
            self._chats.popitem(last=False)

    def get_sequence(
        self, chat_id: int, start_message_id: int, count: int,
        *, thread_id: int | None = None,
    ) -> list[BufferedMessage] | None:
        count = max(1, min(5, count))
        buf = self._chats.get(chat_id)
        if not buf:
            return None
        items = sorted(
            (item for item in buf if item.message_thread_id == thread_id),
            key=lambda item: item.message_id,
        )
        for idx, item in enumerate(items):
            if item.message_id == start_message_id:
                return items[idx : idx + count]
        return None
