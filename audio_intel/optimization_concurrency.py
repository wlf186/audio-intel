"""Bounded in-run model requests with ordered results and durable sibling completion."""
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import TypeVar

Input = TypeVar('Input')
Output = TypeVar('Output')


async def ordered_maps(rows: Sequence[Input], limit: int,
                       run_node: Callable[[Input], Awaitable[Output]]) -> list[Output]:
    """Drain paid in-flight work on node failure. Explicit cancellation stops all workers."""
    pending = iter(enumerate(rows))
    results: dict[int, Output] = {}
    failures: list[Exception] = []

    async def worker() -> None:
        while not failures:
            entry = next(pending, None)
            if entry is None:
                return
            index, row = entry
            try:
                results[index] = await run_node(row)
            except Exception as exc:
                failures.append(exc)
                return

    tasks = [asyncio.create_task(worker()) for _ in range(min(len(rows), max(1, min(4, limit))))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if failures:
        raise failures[0]
    return [results[index] for index in range(len(rows))]
