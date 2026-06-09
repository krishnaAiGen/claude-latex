"""Dedicated thread pool for CPU-bound work (BM25 build/score, NumPy cosine,
pickle, regex parsing).

Why a separate pool: `asyncio.to_thread` uses the loop's *default* executor, which
is shared with all blocking I/O (S3, file reads). If many heavy CPU tasks ran
there at once they'd (a) oversubscribe the CPU — more concurrent CPU threads than
cores just thrashes — and (b) starve I/O offloads behind them. A small, separate
pool sized to the cores bounds heavy-CPU concurrency and isolates it from I/O.

Use `run_cpu(fn, *args)` for CPU-bound offloads; keep plain `asyncio.to_thread`
for blocking *I/O* (disk/network), which belongs on the default pool.
"""
from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

# Modest cap: heavy-CPU tasks are short but core-bound. NumPy/BM25 release the GIL
# so a handful run truly in parallel; beyond ~cores it's just contention.
_CPU_WORKERS = min(8, max(2, (os.cpu_count() or 2)))

cpu_executor = ThreadPoolExecutor(max_workers=_CPU_WORKERS, thread_name_prefix="cpu")


async def run_cpu(fn, *args):
    """Run a sync CPU-bound callable on the dedicated CPU pool and await the result."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(cpu_executor, lambda: fn(*args))
