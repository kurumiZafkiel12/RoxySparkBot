from __future__ import annotations

import io
import logging
import time
from pathlib import Path

from aiogram import Bot

logger = logging.getLogger(__name__)


class AvatarCache:
    """用户头像磁盘缓存（带 TTL 与文件数量上限，避免占用进程堆内存）。"""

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

    def _path_for(self, user_id: int) -> Path:
        return self.cache_dir / f"{user_id}.jpg"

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

    async def get_avatar_bytes(self, bot: Bot, user_id: int) -> bytes | None:
        path = self._path_for(user_id)
        now = time.time()
        if path.is_file():
            try:
                if now - path.stat().st_mtime <= self.ttl_seconds:
                    return path.read_bytes()
            except OSError:
                pass

        try:
            photos = await bot.get_user_profile_photos(user_id, limit=1)
            if not photos.photos:
                return None
            # 选 >= 320px 的清晰头像（2x 超采样裁剪后边缘极锐利）
            sizes = photos.photos[0]
            chosen = sizes[-1]
            for s in sizes:
                if s.width >= 320:
                    chosen = s
                    break
            buf = io.BytesIO()
            await bot.download(chosen.file_id, destination=buf)
            data = buf.getvalue()
            if data:
                path.write_bytes(data)
                self._prune_if_needed()
                return data
        except Exception as exc:
            logger.debug("获取用户 %s 头像失败（将使用首字母头像）: %s", user_id, exc)
        return None
