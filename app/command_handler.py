# Routes wake commands and clarification answers through OpenAI tools to chat replies.

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from app import database
from app.config import Settings
from app.llm import understand_command
from app.tools import TOOL_DEFINITIONS, execute_tool, tool_ask_clarification

logger = logging.getLogger(__name__)


def split_chat_messages(text: str, max_chars: int) -> list[str]:
    """Split text into chunks no longer than max_chars without cutting words when avoidable."""
    clean = text.strip()
    if not clean:
        return []
    limit = max(50, max_chars)
    chunks: list[str] = []

    while len(clean) > limit:
        cut = clean.rfind("\n", 0, limit + 1)
        if cut <= 0:
            cut = clean.rfind(" ", 0, limit + 1)
        if cut <= 0:
            cut = limit
        chunks.append(clean[:cut].rstrip())
        clean = clean[cut:].lstrip()

    if clean:
        chunks.append(clean)
    return chunks


async def send_chat_chunks(
    send_reply: Callable[[str], Awaitable[None]], text: str, max_chars: int
) -> None:
    """Post a reply to Meet chat, splitting into multiple messages if over max_chars."""
    for chunk in split_chat_messages(text, max_chars):
        await send_reply(chunk)


def consume_pending_answer(
    db_path: Any, meeting_id: str, speaker: str
) -> dict[str, Any] | None:
    """Return and delete an unexpired clarification question for speaker, or drop if expired."""
    pending = database.get_pending_question(db_path, meeting_id, speaker)
    if pending is None:
        return None

    database.delete_pending_question(db_path, meeting_id, speaker)
    expires_at = datetime.fromisoformat(str(pending["expires_at"]))
    if datetime.now(timezone.utc) > expires_at:
        logger.info("Clarification window expired for %s; dropping silently", speaker)
        return None
    return pending


_TOOL_ACKS: dict[str, str] = {
    "add_reminder": "Sure {speaker}, I'll save that reminder and add it to Google Calendar.",
    "save_note": "Sure {speaker}, I'll save that note for this meeting.",
}


def _build_tool_ack(
    tool_name: str, args: dict[str, Any], speaker: str, settings: Settings
) -> str | None:
    """Return a brief chat message announcing an action tool before running it."""
    if tool_name == "summarize_meeting":
        if settings.mom_recipient_email.strip():
            return f"Sure {speaker}, I'll prepare the summary, paste it here in chat, and send it to your email."
        return f"Sure {speaker}, I'll prepare the summary and paste it here in chat."
    if tool_name == "schedule_meeting":
        title = str(args.get("title") or "the meeting").strip()
        return f"Sure {speaker}, I'll schedule '{title}' on Google Calendar."
    template = _TOOL_ACKS.get(tool_name)
    return template.format(speaker=speaker) if template else None


async def handle_meeting_command(
    meeting_id: str,
    speaker: str,
    command_text: str,
    settings: Settings,
    send_reply: Callable[[str], Awaitable[None]],
    summarize_fn: Callable[[], Awaitable[Any]],
    llm_client: Any | None = None,
) -> None:
    """Understand one command via OpenAI, run the chosen tool, log it, and reply in chat."""
    tool_name: str | None = None
    try:
        context = database.get_recent_lines(
            settings.database_path, meeting_id, settings.context_lines
        )
        decision = await asyncio.to_thread(
            understand_command,
            command_text,
            speaker,
            context,
            settings,
            TOOL_DEFINITIONS,
            llm_client,
        )

        if decision["type"] == "text":
            reply = str(decision.get("content") or "Done.")
            database.save_command(
                settings.database_path,
                meeting_id,
                speaker,
                command_text,
                "direct_reply",
                reply,
                True,
            )
            await send_chat_chunks(send_reply, reply, settings.max_chat_message_chars)
            return

        tool_name = str(decision["name"])
        args = dict(decision.get("arguments") or {})

        if tool_name == "ask_clarification":
            question = tool_ask_clarification(str(args.get("question", "")))
            expires_at = (
                datetime.now(timezone.utc)
                + timedelta(seconds=settings.clarification_timeout_seconds)
            ).isoformat()
            database.save_pending_question(
                settings.database_path,
                meeting_id,
                speaker,
                command_text,
                question,
                expires_at,
            )
            database.save_command(
                settings.database_path,
                meeting_id,
                speaker,
                command_text,
                tool_name,
                question,
                True,
            )
            await send_chat_chunks(
                send_reply, question, settings.max_chat_message_chars
            )
            return

        ack = _build_tool_ack(tool_name, args, speaker, settings)
        if ack is not None:
            await send_chat_chunks(send_reply, ack, settings.max_chat_message_chars)

        if tool_name == "summarize_meeting":
            summary_res = await summarize_fn()
            if isinstance(summary_res, dict):
                result = str(summary_res.get("chat_text", ""))
                if not summary_res.get("email_sent"):
                    await send_chat_chunks(
                        send_reply,
                        "Note: I couldn't send the summary email right now; please check the Resend settings or server logs.",
                        settings.max_chat_message_chars,
                    )
            else:
                result = str(summary_res)
            database.save_command(
                settings.database_path,
                meeting_id,
                speaker,
                command_text,
                tool_name,
                result,
                True,
            )
            return

        reply = await asyncio.to_thread(
            execute_tool, tool_name, args, settings, meeting_id, speaker
        )
        database.save_command(
            settings.database_path,
            meeting_id,
            speaker,
            command_text,
            tool_name,
            reply,
            True,
        )
        await send_chat_chunks(send_reply, reply, settings.max_chat_message_chars)
    except Exception as exc:
        logger.exception("Command failed (%s): %s", command_text, exc)
        database.save_command(
            settings.database_path,
            meeting_id,
            speaker,
            command_text,
            tool_name,
            str(exc),
            False,
        )
        try:
            await send_chat_chunks(
                send_reply,
                f"Sorry {speaker}, I couldn't complete that right now: {exc}",
                settings.max_chat_message_chars,
            )
        except Exception as chat_exc:
            logger.warning("Failed to send error reply in chat: %s", chat_exc)
