# Builds the Minutes of Meeting, posts the short summary in chat, and emails the full MoM.

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import html
import json
import logging
from typing import Any
from zoneinfo import ZoneInfo

from app import database, email_resend
from app.command_handler import send_chat_chunks
from app.config import Settings
from app.llm import make_summary, update_summary

logger = logging.getLogger(__name__)
_SUMMARY_LOCKS: dict[str, asyncio.Lock] = {}
_ACTION_TOOLS = {"schedule_meeting", "add_reminder", "save_note"}


def _get_lock(meeting_id: str) -> asyncio.Lock:
    """Return a per-meeting asyncio lock to prevent duplicate summary generation."""
    if meeting_id not in _SUMMARY_LOCKS:
        _SUMMARY_LOCKS[meeting_id] = asyncio.Lock()
    return _SUMMARY_LOCKS[meeting_id]


def _format_transcript_text(lines: list[dict[str, Any]]) -> str:
    """Format stored transcript rows as readable speaker lines for the LLM."""
    return "\n".join(
        f"[{row['timestamp']}] {row['speaker']}: {row['text']}" for row in lines
    )


def _bot_actions_from_commands(commands: list[dict[str, Any]]) -> list[str]:
    """Extract successful calendar, reminder, and note actions directly from commands."""
    actions: list[str] = []
    for cmd in commands:
        if cmd.get("success") and cmd.get("tool_name") in _ACTION_TOOLS:
            actions.append(f"{cmd['tool_name']}: {cmd['result']}")
    return actions


def _compute_meeting_timing(
    meeting: dict[str, Any] | None, timezone_name: str
) -> tuple[str, str]:
    """Return human-readable local meeting date and duration strings."""
    tz = ZoneInfo(timezone_name)
    if not meeting or not meeting.get("started_at"):
        now_local = datetime.now(tz)
        return now_local.strftime("%Y-%m-%d %H:%M %Z"), "unknown"

    start = datetime.fromisoformat(str(meeting["started_at"]))
    end_raw = meeting.get("ended_at")
    end = (
        datetime.fromisoformat(str(end_raw)) if end_raw else datetime.now(timezone.utc)
    )
    minutes = max(1, round((end - start).total_seconds() / 60))
    return start.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z"), f"{minutes} min"


def _format_chat_summary(mom: dict[str, Any], bot_actions: list[str]) -> str:
    """Build a concise summary message suitable for Google Meet chat."""
    parts = [f"Meeting Summary: {mom['summary']}"]
    if mom.get("decisions"):
        parts.append("Decisions: " + "; ".join(mom["decisions"][:3]))
    if mom.get("action_items"):
        items = [
            f"{a['task']} ({a['owner']}, {a['deadline']})"
            for a in mom["action_items"][:4]
        ]
        parts.append("Action items: " + "; ".join(items))
    if bot_actions:
        parts.append("Bot actions: " + "; ".join(bot_actions[:4]))
    return "\n".join(parts)


def _format_text_email(
    mom: dict[str, Any],
    bot_actions: list[str],
    meeting_date: str,
    duration: str,
    speakers: list[str],
) -> str:
    """Build the plain-text Minutes of Meeting email body."""
    lines = [
        f"Minutes of Meeting ({meeting_date})",
        f"Duration: {duration}",
        f"Participants seen in captions: {', '.join(speakers) if speakers else 'none recorded'}",
        "",
        "Summary:",
        mom["summary"] or "No summary available.",
        "",
        "Key Points:",
        *([f"- {p}" for p in mom["key_points"]] or ["- None noted"]),
        "",
        "Decisions:",
        *([f"- {d}" for d in mom["decisions"]] or ["- None noted"]),
        "",
        "Action Items:",
        *(
            [
                f"- {a['task']} | Owner: {a['owner']} | Deadline: {a['deadline']}"
                for a in mom["action_items"]
            ]
            or ["- None noted"]
        ),
        "",
        "Assistant Actions Performed:",
        *([f"- {act}" for act in bot_actions] or ["- None"]),
        "",
        "Note: Generated automatically from live captions and may contain errors.",
    ]
    return "\n".join(lines)


def _html_list(items: list[str], empty_label: str = "None noted") -> str:
    """Render an escaped HTML unordered list."""
    if not items:
        return f"<p><em>{html.escape(empty_label)}</em></p>"
    lis = "".join(f"<li>{html.escape(item)}</li>" for item in items)
    return f"<ul>{lis}</ul>"


def _format_html_email(
    mom: dict[str, Any],
    bot_actions: list[str],
    meeting_date: str,
    duration: str,
    speakers: list[str],
) -> str:
    """Build a readable HTML Minutes of Meeting email body."""
    participants = ", ".join(speakers) if speakers else "None recorded"
    action_lines = [
        f"{a['task']} — Owner: {a['owner']} | Deadline: {a['deadline']}"
        for a in mom["action_items"]
    ]
    return (
        "<html><body style='font-family: Arial, sans-serif; line-height: 1.5; color: #222;'>"
        f"<h2>Minutes of Meeting</h2>"
        f"<p><strong>Date:</strong> {html.escape(meeting_date)}<br>"
        f"<strong>Duration:</strong> {html.escape(duration)}<br>"
        f"<strong>Participants seen in captions:</strong> {html.escape(participants)}</p>"
        f"<h3>Summary</h3><p>{html.escape(mom['summary'] or 'No summary available.')}</p>"
        f"<h3>Key Points</h3>{_html_list(mom['key_points'])}"
        f"<h3>Decisions</h3>{_html_list(mom['decisions'])}"
        f"<h3>Action Items</h3>{_html_list(action_lines)}"
        f"<h3>Assistant Actions Performed</h3>{_html_list(bot_actions, 'None')}"
        "<hr><p style='font-size: 12px; color: #666;'>"
        "Generated automatically from live captions and may contain transcription errors.</p>"
        "</body></html>"
    )


async def _post_chat_if_possible(
    send_reply: Callable[[str], Awaitable[None]] | None,
    chat_text: str,
    max_chars: int,
) -> None:
    """Post the chat summary without letting UI errors abort summary persistence."""
    if send_reply is None:
        return
    try:
        await send_chat_chunks(send_reply, chat_text, max_chars)
    except Exception as exc:
        logger.warning("Could not post summary to Meet chat: %s", exc)


async def finalize_meeting_summary(
    meeting_id: str,
    settings: Settings,
    send_reply: Callable[[str], Awaitable[None]] | None = None,
    llm_client: Any | None = None,
    email_fn: Callable[..., str] | None = None,
) -> dict[str, Any]:
    """Generate or incrementally update, store, post in chat, and email the MoM."""
    async with _get_lock(meeting_id):
        existing = database.get_summary(settings.database_path, meeting_id)
        lines = database.get_transcript(settings.database_path, meeting_id)
        latest_line_id = int(lines[-1]["id"]) if lines else 0

        if existing is not None:
            last_id = int(existing.get("last_transcript_id") or 0)
            new_lines = [row for row in lines if int(row["id"]) > last_id]
            if not new_lines:
                await _post_chat_if_possible(
                    send_reply,
                    str(existing["chat_text"]),
                    settings.max_chat_message_chars,
                )
                return {
                    "meeting_id": meeting_id,
                    "created_at": existing["created_at"],
                    "email_sent": bool(existing["email_sent"]),
                    "chat_text": existing["chat_text"],
                    "summary": json.loads(str(existing["summary_json"])),
                }
            prev_mom = json.loads(str(existing["summary_json"]))
            mom = await asyncio.to_thread(
                update_summary,
                prev_mom,
                _format_transcript_text(new_lines),
                settings,
                llm_client,
            )
        else:
            mom = (
                await asyncio.to_thread(
                    make_summary, _format_transcript_text(lines), settings, llm_client
                )
                if lines
                else {
                    "summary": "No captions were recorded during this meeting.",
                    "key_points": [],
                    "decisions": [],
                    "action_items": [],
                }
            )

        bot_actions = _bot_actions_from_commands(
            database.get_commands(settings.database_path, meeting_id)
        )
        chat_text = _format_chat_summary(mom, bot_actions)
        meeting_date, duration = _compute_meeting_timing(
            database.get_meeting(settings.database_path, meeting_id), settings.timezone
        )
        speakers = database.get_speakers(settings.database_path, meeting_id)

        email_sent = False
        sender = email_fn or email_resend.send_mom_email
        try:
            await asyncio.to_thread(
                sender,
                settings.resend_api_key,
                settings.resend_from,
                settings.mom_recipient_email,
                f"Meeting MoM - {meeting_date}",
                _format_html_email(mom, bot_actions, meeting_date, duration, speakers),
                _format_text_email(mom, bot_actions, meeting_date, duration, speakers),
            )
            email_sent = True
        except Exception as exc:
            logger.warning("Failed to email MoM for %s: %s", meeting_id, exc)

        database.save_summary(
            settings.database_path,
            meeting_id,
            json.dumps(mom),
            chat_text,
            email_sent=email_sent,
            last_transcript_id=latest_line_id,
        )
        await _post_chat_if_possible(
            send_reply, chat_text, settings.max_chat_message_chars
        )
        saved = database.get_summary(settings.database_path, meeting_id)
        return {
            "meeting_id": meeting_id,
            "created_at": saved["created_at"] if saved else "",
            "email_sent": email_sent,
            "chat_text": chat_text,
            "summary": mom,
        }
