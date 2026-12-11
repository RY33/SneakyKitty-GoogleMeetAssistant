# Runs one meeting: listens to captions, checks wake words, and sends replies.

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
import logging
import time
from playwright.async_api import async_playwright

from app.captions import stabilize_captions
from app.config import Settings, parse_csv_list
from app.meet_page import (
    enable_captions,
    join_meeting,
    launch_browser_context,
    poll_raw_captions,
    send_chat_message,
)
from app.wake_word import extract_command

logger = logging.getLogger(__name__)
_STREAM_END = object()


@dataclass
class _LoopState:
    """Tracks cooldown and pending multi-line wake commands during one meeting."""

    last_trigger_at: float | None = None
    pending_speaker: str | None = None
    pending_deadline: float = 0.0


def _is_speaker_allowed(speaker: str, allowed_speakers: list[str]) -> bool:
    """Return True when anyone is allowed or speaker matches the allowlist."""
    if not allowed_speakers:
        return True
    normalized = speaker.strip().lower()
    return any(allowed.lower() == normalized for allowed in allowed_speakers)


async def _safe_send(send_reply: Callable[[str], Awaitable[None]], message: str) -> None:
    """Send a reply while catching errors so one failed message never crashes the bot."""
    try:
        await send_reply(message)
        logger.info("reply sent: %s", message)
    except Exception as exc:
        logger.exception("Failed to send reply '%s': %s", message, exc)


async def _next_caption(iterator: AsyncIterator[tuple[str, str]]) -> tuple[str, str] | object:
    """Read one caption line from an async iterator without raising StopAsyncIteration."""
    try:
        return await iterator.__anext__()
    except StopAsyncIteration:
        return _STREAM_END


async def _trigger_reply(
    speaker: str,
    command: str,
    state: _LoopState,
    cooldown_seconds: float,
    send_reply: Callable[[str], Awaitable[None]],
) -> None:
    """Send a reply unless cooldown is active, updating last_trigger_at when sent."""
    now = time.monotonic()
    if state.last_trigger_at is not None and (now - state.last_trigger_at) < cooldown_seconds:
        logger.info("cooldown active; skipping wake trigger from %s", speaker)
        return

    await _safe_send(send_reply, f"Hi {speaker}, I heard you: {command}")
    state.last_trigger_at = now


async def _handle_caption_line(
    speaker: str,
    text: str,
    state: _LoopState,
    wake_phrases: list[str],
    allowed_speakers: list[str],
    settings: Settings,
    send_reply: Callable[[str], Awaitable[None]],
) -> None:
    """Process one stable (speaker, text) line and reply if triggered."""
    logger.info("caption heard (%s): %s", speaker, text)
    if not _is_speaker_allowed(speaker, allowed_speakers):
        logger.debug("ignoring speaker not in ALLOWED_SPEAKERS: %s", speaker)
        return

    now = time.monotonic()
    if state.pending_speaker and speaker.lower() == state.pending_speaker.lower() and now <= state.pending_deadline:
        state.pending_speaker = None
        command = extract_command(text, wake_phrases)
        final_command = command if command is not None else text.strip()
        if final_command:
            await _trigger_reply(speaker, final_command, state, settings.cooldown_seconds, send_reply)
        return

    command = extract_command(text, wake_phrases)
    if command is None:
        logger.debug("no wake phrase in caption from %s", speaker)
        return

    logger.info("wake word detected (%s)", speaker)
    if not command:
        state.pending_speaker = speaker
        state.pending_deadline = now + settings.command_wait_seconds
        return

    await _trigger_reply(speaker, command, state, settings.cooldown_seconds, send_reply)


async def process_captions(
    captions: AsyncIterator[tuple[str, str]],
    send_reply: Callable[[str], Awaitable[None]],
    settings: Settings,
) -> None:
    """Consume (speaker, text) captions and reply when a wake phrase is triggered."""
    wake_phrases = parse_csv_list(settings.wake_phrases)
    allowed = parse_csv_list(settings.allowed_speakers)
    state = _LoopState()
    next_task = asyncio.create_task(_next_caption(captions))

    try:
        while True:
            timeout = max(0.0, state.pending_deadline - time.monotonic()) if state.pending_speaker else None
            done, _ = await asyncio.wait({next_task}, timeout=timeout)
            if not done:
                logger.info("wake word timed out waiting for command from %s", state.pending_speaker)
                state.pending_speaker = None
                continue

            item = next_task.result()
            if item is _STREAM_END:
                break
            next_task = asyncio.create_task(_next_caption(captions))
            speaker, text = item  # type: ignore[misc]
            await _handle_caption_line(speaker, text, state, wake_phrases, allowed, settings, send_reply)
    finally:
        if not next_task.done():
            next_task.cancel()


async def run_meeting(
    meet_link: str,
    settings: Settings,
    set_status: Callable[[str], None] | None = None,
) -> None:
    """Launch the browser, join the Meet call, listen for wake words, and clean up."""
    context = None
    try:
        async with async_playwright() as playwright:
            context = await launch_browser_context(
                playwright,
                settings.bot_profile_dir,
                settings.browser_channel,
                settings.headless,
            )
            page = context.pages[0] if context.pages else await context.new_page()
            await join_meeting(page, meet_link)
            if set_status:
                set_status("in_meeting")
            await enable_captions(page, settings.caption_language)

            stable_stream = stabilize_captions(poll_raw_captions(page), settings.stable_seconds)
            await process_captions(stable_stream, lambda msg: send_chat_message(page, msg), settings)
            if set_status:
                set_status("ended")
    except asyncio.CancelledError:
        if set_status:
            set_status("ended")
        raise
    except Exception as exc:
        logger.exception("Meeting failed for %s: %s", meet_link, exc)
        if set_status:
            set_status("failed")
    finally:
        if context is not None:
            try:
                await context.close()
            except Exception as exc:
                logger.warning("Error closing browser context: %s", exc)
