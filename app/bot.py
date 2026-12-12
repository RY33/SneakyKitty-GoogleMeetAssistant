# Runs one meeting: records captions, handles wake commands, and delivers the final MoM.

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
import logging
import time
import uuid
from playwright.async_api import async_playwright

from app import database
from app.captions import (
    STREAM_END,
    extract_caption_delta,
    next_caption_item,
    stabilize_captions,
)
from app.command_handler import consume_pending_answer, handle_meeting_command
from app.config import Settings, parse_csv_list
from app.meet_page import (
    enable_captions,
    is_meeting_ended,
    join_meeting,
    launch_browser_context,
    poll_raw_captions,
    send_chat_message,
)
from app.summary import finalize_meeting_summary
from app.wake_word import extract_command

logger = logging.getLogger(__name__)


@dataclass
class _LoopState:
    """Tracks cooldown and pending multi-line wake commands during one meeting."""

    last_trigger_at: float | None = None
    pending_speaker: str | None = None
    pending_deadline: float = 0.0
    last_caption_by_speaker: dict[str, str] = field(default_factory=dict)


def _is_speaker_allowed(speaker: str, allowed_speakers: list[str]) -> bool:
    """Return True when anyone is allowed or speaker matches the allowlist."""
    if not allowed_speakers:
        return True
    normalized = speaker.strip().lower()
    return any(allowed.lower() == normalized for allowed in allowed_speakers)


async def _safe_send(
    send_reply: Callable[[str], Awaitable[None]], message: str
) -> None:
    """Send a reply while catching errors so one failed message never crashes the bot."""
    try:
        await send_reply(message)
        logger.info("reply sent: %s", message)
    except Exception as exc:
        logger.exception("Failed to send reply '%s': %s", message, exc)


async def _dispatch_command(
    speaker: str,
    command: str,
    state: _LoopState,
    cooldown_seconds: float,
    send_reply: Callable[[str], Awaitable[None]],
    command_handler: Callable[[str, str], Awaitable[None]] | None,
) -> None:
    """Run command_handler (or Phase 1 echo) unless cooldown is active."""
    now = time.monotonic()
    if (
        state.last_trigger_at is not None
        and (now - state.last_trigger_at) < cooldown_seconds
    ):
        logger.info("cooldown active; skipping wake trigger from %s", speaker)
        return

    state.last_trigger_at = now
    if command_handler is not None:
        await command_handler(speaker, command)
    else:
        await _safe_send(send_reply, f"Hi {speaker}, I heard you: {command}")


async def _handle_caption_line(
    speaker: str,
    text: str,
    state: _LoopState,
    wake_phrases: list[str],
    allowed_speakers: list[str],
    settings: Settings,
    send_reply: Callable[[str], Awaitable[None]],
    line_recorder: Callable[[str, str], None] | None = None,
    command_handler: Callable[[str, str], Awaitable[None]] | None = None,
    pending_checker: Callable[[str, str], Awaitable[bool]] | None = None,
) -> None:
    """Process one stable (speaker, text) line: record it, check wake words, and handle commands."""
    logger.info("caption heard (%s): %s", speaker, text)
    speaker_key = speaker.strip().lower()
    previous_text = state.last_caption_by_speaker.get(speaker_key, "")
    state.last_caption_by_speaker[speaker_key] = text
    delta_text = extract_caption_delta(previous_text, text)
    if not delta_text:
        return
    if line_recorder is not None:
        line_recorder(speaker, delta_text)
    if not _is_speaker_allowed(speaker, allowed_speakers):
        return

    now = time.monotonic()
    if (
        state.pending_speaker
        and speaker_key == state.pending_speaker.lower()
        and now <= state.pending_deadline
    ):
        state.pending_speaker = None
        command = extract_command(delta_text, wake_phrases)
        final_command = command if command is not None else delta_text.strip()
        if final_command:
            await _dispatch_command(
                speaker,
                final_command,
                state,
                settings.cooldown_seconds,
                send_reply,
                command_handler,
            )
        return

    command = extract_command(delta_text, wake_phrases)
    if command is None:
        if pending_checker is not None and await pending_checker(speaker, delta_text):
            return
        return

    logger.info("wake word detected (%s)", speaker)
    if not command:
        state.pending_speaker = speaker
        state.pending_deadline = now + settings.command_wait_seconds
        return
    await _dispatch_command(
        speaker, command, state, settings.cooldown_seconds, send_reply, command_handler
    )


async def process_captions(
    captions: AsyncIterator[tuple[str, str]],
    send_reply: Callable[[str], Awaitable[None]],
    settings: Settings,
    line_recorder: Callable[[str, str], None] | None = None,
    command_handler: Callable[[str, str], Awaitable[None]] | None = None,
    pending_checker: Callable[[str, str], Awaitable[bool]] | None = None,
) -> None:
    """Consume (speaker, text) captions and handle wake commands or clarification answers."""
    wake_phrases = parse_csv_list(settings.wake_phrases)
    allowed = parse_csv_list(settings.allowed_speakers)
    state = _LoopState()
    next_task = asyncio.create_task(next_caption_item(captions))

    try:
        while True:
            timeout = (
                max(0.0, state.pending_deadline - time.monotonic())
                if state.pending_speaker
                else None
            )
            done, _ = await asyncio.wait({next_task}, timeout=timeout)
            if not done:
                logger.info(
                    "wake word timed out waiting for command from %s",
                    state.pending_speaker,
                )
                state.pending_speaker = None
                continue

            item = next_task.result()
            if item is STREAM_END:
                break
            next_task = asyncio.create_task(next_caption_item(captions))
            speaker, text = item  # type: ignore[misc]
            await _handle_caption_line(
                speaker,
                text,
                state,
                wake_phrases,
                allowed,
                settings,
                send_reply,
                line_recorder=line_recorder,
                command_handler=command_handler,
                pending_checker=pending_checker,
            )
    finally:
        if not next_task.done():
            next_task.cancel()


async def run_meeting_session(
    meeting_id: str,
    captions: AsyncIterator[tuple[str, str]],
    send_reply: Callable[[str], Awaitable[None]],
    settings: Settings,
    llm_client: object | None = None,
    email_fn: Callable[..., str] | None = None,
    can_post_final: Callable[[], Awaitable[bool]] | None = None,
) -> None:
    """Run the full Phase 2 caption loop and end-of-meeting summary for any caption stream."""

    async def summarize_now() -> dict[str, object]:
        return await finalize_meeting_summary(
            meeting_id,
            settings,
            send_reply=send_reply,
            llm_client=llm_client,
            email_fn=email_fn,
        )

    async def on_command(speaker: str, command: str) -> None:
        database.delete_pending_question(settings.database_path, meeting_id, speaker)
        await handle_meeting_command(
            meeting_id,
            speaker,
            command,
            settings,
            send_reply,
            summarize_now,
            llm_client=llm_client,
        )

    async def check_pending(speaker: str, answer_text: str) -> bool:
        pending = consume_pending_answer(settings.database_path, meeting_id, speaker)
        if pending is None:
            return False
        combined = f"Original request: {pending['original_request']}\nClarification asked: {pending['question']}\nSpeaker answered: {answer_text}"
        await handle_meeting_command(
            meeting_id,
            speaker,
            combined,
            settings,
            send_reply,
            summarize_now,
            llm_client=llm_client,
        )
        return True

    await process_captions(
        captions,
        send_reply,
        settings,
        line_recorder=lambda spk, txt: database.save_line(
            settings.database_path, meeting_id, spk, txt
        ),
        command_handler=on_command,
        pending_checker=check_pending,
    )
    if database.get_transcript(settings.database_path, meeting_id):
        post_reply = (
            send_reply if (can_post_final is None or await can_post_final()) else None
        )
        await finalize_meeting_summary(
            meeting_id,
            settings,
            send_reply=post_reply,
            llm_client=llm_client,
            email_fn=email_fn,
        )


async def run_meeting(
    meet_link: str,
    settings: Settings,
    set_status: Callable[[str], None] | None = None,
    meeting_id: str | None = None,
) -> None:
    """Launch the browser, join Meet, run the Phase 2 assistant loop, and clean up."""
    active_id = meeting_id or uuid.uuid4().hex[:8]
    database.init_db(settings.database_path)
    if database.get_meeting(settings.database_path, active_id) is None:
        database.create_meeting(settings.database_path, active_id, meet_link, "joining")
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
            stable = stabilize_captions(
                poll_raw_captions(page, caption_language=settings.caption_language),
                settings.stable_seconds,
            )
            await run_meeting_session(
                active_id,
                stable,
                lambda msg: send_chat_message(page, msg),
                settings,
                can_post_final=lambda: _can_still_post(page),
            )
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


async def _can_still_post(page: object) -> bool:
    """Return True if the Meet tab is still open and in-call so final chat post can run."""
    return not await is_meeting_ended(page)  # type: ignore[arg-type]
