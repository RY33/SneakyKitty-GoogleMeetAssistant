# Unit tests for stabilizing live caption updates into finished lines.

import asyncio
from collections.abc import AsyncIterator
import pytest

from app.captions import stabilize_captions


async def _raw_updates(steps: list[tuple[float, tuple[str, str]]]) -> AsyncIterator[tuple[str, str]]:
    """Emit raw caption updates separated by short delays."""
    for delay, line in steps:
        await asyncio.sleep(delay)
        yield line


@pytest.mark.asyncio
async def test_emits_only_after_line_is_stable_and_never_duplicates() -> None:
    stream = _raw_updates([
        (0.01, ("Alice", "Hey")),
        (0.02, ("Alice", "Hey sneaky")),
        (0.02, ("Alice", "Hey sneaky kitty")),
        (0.12, ("Alice", "Hey sneaky kitty")),
        (0.05, ("Bob", "Hello everyone")),
        (0.12, ("Alice", "Hey sneaky kitty")),
        (0.12, ("Bob", "Hello everyone")),
    ])

    results = [item async for item in stabilize_captions(stream, stable_seconds=0.08)]
    assert results == [
        ("Alice", "Hey sneaky kitty"),
        ("Bob", "Hello everyone"),
    ]
