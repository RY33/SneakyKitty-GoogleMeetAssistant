# Stabilizes live caption updates so each finished line is emitted once.

import asyncio
from collections.abc import AsyncIterator, Iterable
from difflib import SequenceMatcher
import time

STREAM_END = object()


async def next_caption_item(
    iterator: AsyncIterator[tuple[str, str]],
) -> tuple[str, str] | object:
    """Read one item from an async iterator without raising StopAsyncIteration."""
    try:
        return await iterator.__anext__()
    except StopAsyncIteration:
        return STREAM_END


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
    pending_task = asyncio.create_task(next_caption_item(raw_lines))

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
            if item is STREAM_END:
                break

            pending_task = asyncio.create_task(next_caption_item(raw_lines))
            cleaned = _clean_line(item)  # type: ignore[arg-type]
            if cleaned is not None and cleaned != current:
                current = cleaned
                last_changed = time.monotonic()
    finally:
        if not pending_task.done():
            pending_task.cancel()


def _normalize_word(word: str) -> str:
    """Lowercase a word and strip edge punctuation for caption diff alignment."""
    return word.strip(".,!?;:\"'()[]{}").lower()


def extract_caption_delta(previous_text: str, current_text: str) -> str:
    """Return only newly appended words when Meet extends a speaker's caption block."""
    prev_norms = [
        _normalize_word(w) for w in previous_text.split() if _normalize_word(w)
    ]
    curr_pairs = [
        (w, _normalize_word(w)) for w in current_text.split() if _normalize_word(w)
    ]
    if not prev_norms or not curr_pairs:
        return current_text.strip()

    curr_norms = [norm for _, norm in curr_pairs]
    if (
        len(curr_norms) >= len(prev_norms)
        and curr_norms[: len(prev_norms)] == prev_norms
    ):
        return " ".join(raw for raw, _ in curr_pairs[len(prev_norms) :])

    matcher = SequenceMatcher(None, prev_norms, curr_norms, autojunk=False)
    for i, j, n in reversed(matcher.get_matching_blocks()):
        if n > 0 and i + n == len(prev_norms) and (n >= 2 or len(prev_norms) == 1):
            return " ".join(raw for raw, _ in curr_pairs[j + n :])

    return current_text.strip()


async def fake_captions(
    lines: Iterable[tuple[str, str]] | None = None,
    delay_seconds: float = 0.05,
) -> AsyncIterator[tuple[str, str]]:
    """Yield scripted (speaker, text) lines for testing or running a full demo meeting."""
    script = (
        list(lines)
        if lines is not None
        else [
            ("Alex", "Morning everyone, thanks for joining the sprint sync."),
            ("Sam", "Hey sneaky kitty, give me an intro"),
            ("Alex", "Can we review the API rollout timeline next?"),
            ("Alex", "Hey sneaky kitty, save a note that we will ship v2 on Friday"),
            ("Sam", "Hello kitty, schedule a design review meeting"),
            ("Sam", "Make it tomorrow at 3 PM for 30 minutes"),
            ("Alex", "Hey sneaky kitty, remind me at 5 PM today to send the invoice"),
            ("Sam", "Hello kitty, order pizza for the team"),
            ("Alex", "Great, I think we covered everything for today."),
            ("Alex", "Hey sneaky kitty, wrap up and summarize the meeting"),
        ]
    )
    for speaker, text in script:
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)
        yield (speaker, text)
