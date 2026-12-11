# Stabilizes live caption updates so each finished line is emitted once.

import asyncio
from collections.abc import AsyncIterator, Iterable
import time

_STREAM_END = object()


async def _next_item(iterator: AsyncIterator[tuple[str, str]]) -> tuple[str, str] | object:
    """Read one item from an async iterator without raising StopAsyncIteration."""
    try:
        return await iterator.__anext__()
    except StopAsyncIteration:
        return _STREAM_END


def _clean_line(item: tuple[str, str]) -> tuple[str, str] | None:
    """Normalize speaker and text, returning None if the caption text is empty."""
    speaker = item[0].strip() or "Unknown"
    text = " ".join(item[1].split())
    return (speaker, text) if text else None


async def stabilize_captions(
    raw_lines: AsyncIterator[tuple[str, str]],
    stable_seconds: float,
) -> AsyncIterator[tuple[str, str]]:
    """Yield (speaker, text) only after a line stays unchanged for stable_seconds."""
    current: tuple[str, str] | None = None
    last_changed = 0.0
    emitted: set[tuple[str, str]] = set()
    pending_task = asyncio.create_task(_next_item(raw_lines))

    try:
        while True:
            timeout = None
            if current is not None and current not in emitted:
                remaining = (last_changed + stable_seconds) - time.monotonic()
                timeout = max(0.0, remaining)

            done, _ = await asyncio.wait({pending_task}, timeout=timeout)
            if not done:
                if current is not None and current not in emitted:
                    emitted.add(current)
                    yield current
                continue

            item = pending_task.result()
            if item is _STREAM_END:
                break

            pending_task = asyncio.create_task(_next_item(raw_lines))
            cleaned = _clean_line(item)  # type: ignore[arg-type]
            if cleaned is not None and cleaned != current:
                current = cleaned
                last_changed = time.monotonic()
    finally:
        if not pending_task.done():
            pending_task.cancel()


async def fake_captions(
    lines: Iterable[tuple[str, str]] | None = None,
    delay_seconds: float = 0.05,
) -> AsyncIterator[tuple[str, str]]:
    """Yield scripted (speaker, text) lines for testing the bot without Google Meet."""
    script = list(lines) if lines is not None else [
        ("Alex", "Can everyone see my screen?"),
        ("Alex", "Hey sneaky kitty, summarize the last point"),
        ("Sam", "hello kitty"),
        ("Sam", "what is on our agenda today"),
    ]
    for speaker, text in script:
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)
        yield (speaker, text)
