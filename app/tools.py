# OpenAI tool definitions and one small handler function per assistant tool.

from typing import Any

from app import calendar_google, database
from app.config import Settings

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "give_intro",
            "description": "Give a short introduction about the meeting owner using OWNER_BIO.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_meeting",
            "description": "Create a Google Calendar event at a specific date and time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short meeting title."},
                    "start_iso": {
                        "type": "string",
                        "description": "Start time in ISO-8601 format.",
                    },
                    "duration_minutes": {
                        "type": "integer",
                        "description": "Length in minutes, e.g. 30.",
                    },
                    "attendee_emails": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional attendee email addresses.",
                    },
                },
                "required": ["title", "start_iso", "duration_minutes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_reminder",
            "description": "Save a reminder in the database and create a Google Calendar popup reminder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "What to remember."},
                    "remind_at_iso": {
                        "type": "string",
                        "description": "Reminder time in ISO-8601 format.",
                    },
                },
                "required": ["text", "remind_at_iso"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": "Save a note or action item to the database for this meeting.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "The note text to save."}
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "summarize_meeting",
            "description": "Analyze the meeting transcript, post a summary in chat, and email the MoM.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_clarification",
            "description": "Ask the speaker a short follow-up question when required details are missing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Short question for the speaker.",
                    }
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cannot_do",
            "description": "Politely explain why a request is outside the assistant's capabilities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Short friendly explanation.",
                    }
                },
                "required": ["reason"],
            },
        },
    },
]


def tool_give_intro(settings: Settings) -> str:
    """Return a brief intro about the owner based on OWNER_NAME and OWNER_BIO."""
    name = settings.owner_name.strip() or "the meeting owner"
    bio = settings.owner_bio.strip()
    if not bio:
        return f"I'm {settings.bot_display_name}, assisting {name} (no bio has been added yet)."
    return f"I'm {settings.bot_display_name}, assisting {name}. {bio}"


def tool_schedule_meeting(
    settings: Settings,
    title: str,
    start_iso: str,
    duration_minutes: int = 30,
    attendee_emails: list[str] | None = None,
) -> str:
    """Create a Google Calendar event and return a brief confirmation."""
    event = calendar_google.create_calendar_event(
        token_file=settings.google_token_file,
        title=title,
        start_iso=start_iso,
        duration_minutes=int(duration_minutes),
        timezone_name=settings.timezone,
        attendee_emails=attendee_emails,
    )
    return f"Scheduled '{event['title']}' at {event['start_iso']}."


def tool_add_reminder(
    settings: Settings, meeting_id: str, speaker: str, text: str, remind_at_iso: str
) -> str:
    """Create a Calendar event with a popup reminder and persist it in SQLite."""
    event = calendar_google.create_calendar_event(
        token_file=settings.google_token_file,
        title=f"Reminder: {text}",
        start_iso=remind_at_iso,
        duration_minutes=15,
        timezone_name=settings.timezone,
        popup_reminder_minutes=0,
    )
    database.save_reminder(
        settings.database_path,
        meeting_id,
        speaker,
        text,
        event["start_iso"],
        calendar_event_id=event["id"],
    )
    return f"Reminder saved for {event['start_iso']}: {text}"


def tool_save_note(settings: Settings, meeting_id: str, speaker: str, text: str) -> str:
    """Save a meeting note in SQLite and return a brief confirmation."""
    database.save_note(settings.database_path, meeting_id, speaker, text)
    return f"Saved note: {text}"


def tool_ask_clarification(question: str) -> str:
    """Return the follow-up question to post in Meet chat."""
    return question.strip() or "Could you share the missing details for that request?"


def tool_cannot_do(reason: str) -> str:
    """Return a short, friendly inability explanation."""
    return reason.strip() or "Sorry, I don't have a tool to do that yet."


def execute_tool(
    name: str,
    arguments: dict[str, Any],
    settings: Settings,
    meeting_id: str,
    speaker: str,
) -> str:
    """Run one synchronous assistant tool by name and return a short reply string."""
    if name == "give_intro":
        return tool_give_intro(settings)
    if name == "schedule_meeting":
        return tool_schedule_meeting(
            settings,
            title=str(arguments["title"]),
            start_iso=str(arguments["start_iso"]),
            duration_minutes=int(arguments.get("duration_minutes", 30)),
            attendee_emails=arguments.get("attendee_emails"),
        )
    if name == "add_reminder":
        return tool_add_reminder(
            settings,
            meeting_id,
            speaker,
            str(arguments["text"]),
            str(arguments["remind_at_iso"]),
        )
    if name == "save_note":
        return tool_save_note(settings, meeting_id, speaker, str(arguments["text"]))
    if name == "ask_clarification":
        return tool_ask_clarification(str(arguments.get("question", "")))
    if name == "cannot_do":
        return tool_cannot_do(str(arguments.get("reason", "")))
    return f"Sorry, I do not recognize tool '{name}'."
