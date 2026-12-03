"""将容器中配置的 SQLite 数据库快照写到标准输出。"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> None:
    configured = os.getenv("DB_PATH", "").strip() or "data/roxyspark.db"
    source = Path(configured).resolve()
    try:
        source.stat()
    except FileNotFoundError:
        return

    with TemporaryDirectory() as temp_dir:
        snapshot = Path(temp_dir) / "roxyspark.db"
        with (
            closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", timeout=10, uri=True)) as src,
            closing(sqlite3.connect(snapshot)) as dest,
        ):
            src.backup(dest)
            if dest.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError("SQLite 备份完整性校验失败")
        with snapshot.open("rb") as data:
            shutil.copyfileobj(data, sys.stdout.buffer)


if __name__ == "__main__":
    main()
