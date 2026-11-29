from __future__ import annotations

import asyncio
import gc
import os
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from bot.db import Database, StatsRepo
from bot.render.fonts import FontManager
from bot.render.pool import RenderPool
from bot.render.quote_renderer import QuoteItem, render_quote_sticker_webp
from bot.render.wordcloud_renderer import render_wordcloud_png
from bot.services.stats_service import StatsService
from bot.services.tokenizer import Tokenizer


def get_rss_mb() -> float:
    """无额外依赖获取当前进程常驻物理内存（RSS，单位 MB）。"""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        handle = k32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return counters.WorkingSetSize / (1024 * 1024)
        return 0.0

    # Linux /proc/self/status
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return kb / 1024.0
    except OSError:
        pass
    return 0.0


async def main() -> None:
    print(f"[RSS] 初始导入后: {get_rss_mb():.1f} MB")

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "bench.db")
        await db.connect()
        repo = StatsRepo(db)
        tok = Tokenizer()
        svc = StatsService(repo, tok)

        # 触发 jieba 词典懒加载并模拟 100 条群消息写入
        t0 = time.perf_counter()
        for i in range(100):
            await svc.record_text_message(
                chat_id=-1001,
                user_id=100 + (i % 10),
                display_name=f"群友{i % 10}",
                username=f"user{i % 10}",
                text=f"今天群里讨论爆裂魔法、群抽奖活动和贴纸渲染优化，第 {i} 条测试消息",
            )
        t1 = time.perf_counter()
        print(f"[RSS] jieba 加载 + 100 条消息写入后: {get_rss_mb():.1f} MB (耗时 {(t1 - t0)*1000:.0f} ms)")

        fm = FontManager()
        pool = RenderPool(concurrency=2)
        freqs, _, _ = await svc.get_wordcloud_data(-1001, "today")

        # 并发执行 5 次词云 + 5 次 /q 贴纸渲染
        quote_items = [
            QuoteItem(user_id=101, display_name="惠惠", text="爆裂魔法天下第一！🔥"),
            QuoteItem(user_id=102, display_name="和真", text="内存一定要稳在 180MB 以内！"),
        ]
        t2 = time.perf_counter()
        tasks = [
            pool.run(render_wordcloud_png, freqs, fm, "压测词云") for _ in range(5)
        ] + [
            pool.run(render_quote_sticker_webp, quote_items, fm) for _ in range(5)
        ]
        outputs = await asyncio.gather(*tasks)
        t3 = time.perf_counter()
        del outputs
        gc.collect()

        rss_after = get_rss_mb()
        print(
            f"[RSS] 10 次并发渲染后 (Semaphore=2): {rss_after:.1f} MB (总耗时 {(t3 - t2)*1000:.0f} ms)"
        )

        pool.shutdown()
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
