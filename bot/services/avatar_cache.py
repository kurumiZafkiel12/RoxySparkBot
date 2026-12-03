from __future__ import annotations

import io
import logging
from pathlib import Path

from aiogram import Bot

logger = logging.getLogger(__name__)


class AvatarCache:
    """用户头像磁盘缓存：优先读取当前生效最新头像并按 file_unique_id 缓存，换头像即时刷新。"""

    def __init__(
        self,
        cache_dir: str | Path,
        ttl_seconds: int = 86400,
        max_files: int = 200,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = ttl_seconds
        self.max_files = max_files

    def _path_for(self, user_id: int, unique_id: str) -> Path:
        safe_uid = "".join(ch for ch in unique_id if ch.isalnum() or ch in {"-", "_"})[:48]
        return self.cache_dir / f"{user_id}_{safe_uid or 'latest'}.jpg"

    def _cleanup_user_old_files(self, user_id: int, keep_path: Path) -> None:
        for old in self.cache_dir.glob(f"{user_id}_*.jpg"):
            if old != keep_path:
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    pass
        legacy = self.cache_dir / f"{user_id}.jpg"
        if legacy.is_file() and legacy != keep_path:
            try:
                legacy.unlink(missing_ok=True)
            except OSError:
                pass

    def _prune_if_needed(self) -> None:
        files = list(self.cache_dir.glob("*.jpg"))
        if len(files) <= self.max_files:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for old in files[: len(files) - self.max_files]:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass

    async def _resolve_latest_avatar_file(
        self, bot: Bot, user_id: int
    ) -> tuple[str, str] | None:
        """返回用户当前最新生效头像的 (file_id, file_unique_id)。"""
        # 1. 优先通过 get_chat 获取当前正在展示的主头像（big_file_id 为 640x640 高清图）
        try:
            chat = await bot.get_chat(user_id)
            photo = getattr(chat, "photo", None)
            if photo is not None and getattr(photo, "big_file_id", None):
                return (
                    str(photo.big_file_id),
                    str(getattr(photo, "big_file_unique_id", "") or photo.big_file_id),
                )
        except Exception as exc:
            logger.debug("get_chat(%s) 获取头像失败，降级到 profile_photos: %s", user_id, exc)

        # 2. 备用：读取用户头像列表第一张（最近一次上传的头像）
        try:
            photos = await bot.get_user_profile_photos(user_id, limit=1)
            if not photos.photos:
                return None
            sizes = photos.photos[0]
            chosen = sizes[-1]
            for s in sizes:
                if s.width >= 320:
                    chosen = s
                    break
            return (
                str(chosen.file_id),
                str(getattr(chosen, "file_unique_id", "") or chosen.file_id),
            )
        except Exception as exc:
            logger.debug("get_user_profile_photos(%s) 失败: %s", user_id, exc)
            return None

    async def get_avatar_bytes(self, bot: Bot, user_id: int) -> bytes | None:
        resolved = await self._resolve_latest_avatar_file(bot, user_id)
        if not resolved:
            return None
        file_id, unique_id = resolved
        path = self._path_for(user_id, unique_id)

        if path.is_file():
            try:
                return path.read_bytes()
            except OSError:
                pass

        try:
            buf = io.BytesIO()
            await bot.download(file_id, destination=buf)
            data = buf.getvalue()
            if data:
                path.write_bytes(data)
                self._cleanup_user_old_files(user_id, keep_path=path)
                self._prune_if_needed()
                return data
        except Exception as exc:
            logger.debug("下载用户 %s 头像失败（将使用首字母头像）: %s", user_id, exc)
        return None
