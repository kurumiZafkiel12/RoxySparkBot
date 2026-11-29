from __future__ import annotations

import logging
import re
from pathlib import Path
from threading import Lock

import jieba

from bot.config import PROJECT_ROOT

logger = logging.getLogger(__name__)

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
MENTION_RE = re.compile(r"@[A-Za-z0-9_]{3,}")
# 仅保留中文、英文字母与下划线数字混合词（纯数字会被后续规则过滤）
TOKEN_VALID_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z0-9_]+$")
PURE_DIGIT_RE = re.compile(r"^[0-9_]+$")
REPEAT_LAUGH_RE = re.compile(r"^(哈+|呵+|嘻+|嘿+|啊+|哦+|嗯+|w+|h+)$", re.IGNORECASE)

MAX_TEXT_LEN = 500


class Tokenizer:
    """线程安全的轻量分词器：单例懒加载 jieba + 停用词与噪声过滤。"""

    _jieba_init_lock = Lock()
    _jieba_ready = False

    def __init__(self, custom_stopwords_path: str | Path | None = None) -> None:
        self.stopwords: set[str] = set()
        default_path = PROJECT_ROOT / "assets" / "stopwords.txt"
        self._load_stopwords_file(default_path)
        if custom_stopwords_path:
            self._load_stopwords_file(Path(custom_stopwords_path))

    def _load_stopwords_file(self, path: Path) -> None:
        if not path.is_file():
            return
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                word = line.strip().lower()
                if word and not word.startswith("#"):
                    self.stopwords.add(word)

    @classmethod
    def _ensure_jieba(cls) -> None:
        if cls._jieba_ready:
            return
        with cls._jieba_init_lock:
            if not cls._jieba_ready:
                jieba.setLogLevel(logging.WARNING)
                jieba.initialize()
                cls._jieba_ready = True

    def clean_text(self, text: str) -> str:
        if not text:
            return ""
        text = text.strip()
        if len(text) > MAX_TEXT_LEN:
            text = text[:MAX_TEXT_LEN]
        text = URL_RE.sub(" ", text)
        text = MENTION_RE.sub(" ", text)
        return text.strip()

    def is_eligible_message(self, text: str | None) -> bool:
        if not text:
            return False
        stripped = text.strip()
        if not stripped or stripped.startswith("/"):
            return False
        cleaned = self.clean_text(stripped)
        if len(cleaned) < 2:
            return False
        if PURE_DIGIT_RE.match(cleaned):
            return False
        return True

    def tokenize(self, text: str) -> list[str]:
        cleaned = self.clean_text(text)
        if len(cleaned) < 2:
            return []
        self._ensure_jieba()

        tokens: list[str] = []
        for raw in jieba.cut(cleaned, cut_all=False):
            token = raw.strip().lower()
            if len(token) < 2:
                continue
            if not TOKEN_VALID_RE.match(token):
                continue
            if PURE_DIGIT_RE.match(token):
                continue
            if REPEAT_LAUGH_RE.match(token):
                continue
            if token in self.stopwords:
                continue
            tokens.append(token)
        return tokens
