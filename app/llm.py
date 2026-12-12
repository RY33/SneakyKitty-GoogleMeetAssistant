# OpenAI calls for understanding wake commands (tool calling) and summarizing transcripts.

from datetime import datetime
import json
import logging
from typing import Any
from zoneinfo import ZoneInfo

from openai import OpenAI

from app.config import Settings

logger = logging.getLogger(__name__)

_SUMMARY_SYSTEM_PROMPT = (
    "You create structured Minutes of Meeting from a meeting transcript. "
    "Return valid JSON only with keys: "
    '"summary" (string, 3-4 lines), '
    '"key_points" (array of strings), '
    '"decisions" (array of strings), '
    '"action_items" (array of objects with "owner", "task", "deadline"). '
    "Use only what is in the transcript. Do not invent facts. "
    'If an owner or deadline is not stated, write "not specified".'
)

_UPDATE_SUMMARY_SYSTEM_PROMPT = (
    "You update an existing Minutes of Meeting JSON with new transcript lines from later in the same meeting. "
    "Keep accurate details from the existing summary and integrate any new topics, decisions, or action items from the new transcript. "
    "Return valid JSON only with keys: "
    '"summary" (string, 3-4 lines), '
    '"key_points" (array of strings), '
    '"decisions" (array of strings), '
    '"action_items" (array of objects with "owner", "task", "deadline"). '
    "Use only what is in the existing summary and new transcript. Do not invent facts. "
    'If an owner or deadline is not stated, write "not specified".'
)


def _get_client(settings: Settings, client: Any | None) -> Any:
    """Return the injected OpenAI client or create one from settings."""
    if client is not None:
        return client
    if not settings.openai_api_key.strip():
        raise RuntimeError("OPENAI_API_KEY is not configured")
    return OpenAI(api_key=settings.openai_api_key.strip())


def _build_command_system_prompt(settings: Settings) -> str:
    """Build the system prompt with identity, current local time, and strict rules."""
    now_local = datetime.now(ZoneInfo(settings.timezone))
    owner = settings.owner_name.strip() or "the meeting owner"
    bio = settings.owner_bio.strip() or "No bio provided."
    return (
        f"You are {settings.bot_display_name}, a helpful Google Meet assistant for {owner}.\n"
        f"Owner bio: {bio}\n"
        f"Current date and time: {now_local.strftime('%Y-%m-%d %H:%M %Z')} ({settings.timezone}).\n"
        "Rules:\n"
        "- Reply in at most 2 sentences.\n"
        "- Never invent dates, times, emails, or facts.\n"
        "- If required information is missing (for example no time for a meeting or reminder), "
        "call ask_clarification.\n"
        "- If the request is outside your available tools, call cannot_do.\n"
        "- Prefer calling the matching tool instead of answering in plain text."
    )


def _format_context(context_lines: list[dict[str, Any]]) -> str:
    """Format recent transcript rows as readable speaker lines."""
    if not context_lines:
        return "(no prior transcript lines)"
    return "\n".join(f"{row['speaker']}: {row['text']}" for row in context_lines)


def understand_command(
    command: str,
    speaker: str,
    context_lines: list[dict[str, Any]],
    settings: Settings,
    tools: list[dict[str, Any]],
    client: Any | None = None,
) -> dict[str, Any]:
    """Ask OpenAI which tool to run for a speaker's command and return the parsed choice."""
    openai_client = _get_client(settings, client)
    user_prompt = (
        f"Recent transcript:\n{_format_context(context_lines)}\n\n"
        f"Speaker: {speaker}\n"
        f"Request: {command}"
    )
    response = openai_client.chat.completions.create(
        model=settings.openai_model,
        messages=[
            {"role": "system", "content": _build_command_system_prompt(settings)},
            {"role": "user", "content": user_prompt},
        ],
        tools=tools,
        tool_choice="auto",
    )
    message = response.choices[0].message
    if message.tool_calls:
        call = message.tool_calls[0]
        args = json.loads(call.function.arguments or "{}")
        logger.info("LLM selected tool '%s' for %s", call.function.name, speaker)
        return {"type": "tool_call", "name": call.function.name, "arguments": args}

    return {"type": "text", "content": (message.content or "").strip()}


def _split_transcript(text: str, max_chars: int) -> list[str]:
    """Split a long transcript on line boundaries so each chunk fits max_chars."""
    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in text.splitlines():
        if len(line) > max_chars:
            if current_lines:
                chunks.append("\n".join(current_lines))
                current_lines, current_len = [], 0
            for idx in range(0, len(line), max_chars):
                chunks.append(line[idx : idx + max_chars])
            continue

        added_len = len(line) + (1 if current_lines else 0)
        if current_len + added_len > max_chars and current_lines:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += added_len

    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks or [text]


def _normalize_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """Ensure all expected MoM JSON fields exist with safe defaults."""
    items = []
    for item in raw.get("action_items") or []:
        if isinstance(item, dict):
            items.append(
                {
                    "owner": str(item.get("owner") or "not specified"),
                    "task": str(item.get("task") or "not specified"),
                    "deadline": str(item.get("deadline") or "not specified"),
                }
            )
    return {
        "summary": str(raw.get("summary") or "").strip(),
        "key_points": [
            str(point) for point in (raw.get("key_points") or []) if str(point).strip()
        ],
        "decisions": [
            str(dec) for dec in (raw.get("decisions") or []) if str(dec).strip()
        ],
        "action_items": items,
    }


def _call_summary_json(
    user_content: str,
    settings: Settings,
    openai_client: Any,
    system_prompt: str = _SUMMARY_SYSTEM_PROMPT,
) -> dict[str, Any]:
    """Run one JSON-mode OpenAI call to extract or merge MoM fields."""
    response = openai_client.chat.completions.create(
        model=settings.openai_model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    )
    content = response.choices[0].message.content or "{}"
    return _normalize_summary(json.loads(content))


def make_summary(
    transcript_text: str, settings: Settings, client: Any | None = None
) -> dict[str, Any]:
    """Generate structured MoM JSON from a transcript, chunking only above MAX_TRANSCRIPT_CHARS."""
    openai_client = _get_client(settings, client)
    limit = max(1, settings.max_transcript_chars)
    if len(transcript_text) <= limit:
        return _call_summary_json(
            f"Transcript:\n{transcript_text}", settings, openai_client
        )

    chunks = _split_transcript(transcript_text, limit)
    logger.info(
        "Transcript exceeds %d chars; summarizing in %d chunks", limit, len(chunks)
    )
    partials = [
        _call_summary_json(
            f"Transcript part {idx + 1} of {len(chunks)}:\n{chunk}",
            settings,
            openai_client,
        )
        for idx, chunk in enumerate(chunks)
    ]
    merged_input = (
        "Merge these partial meeting summaries into one final MoM JSON:\n"
        + json.dumps(partials)
    )
    return _call_summary_json(merged_input, settings, openai_client)


def update_summary(
    existing_summary: dict[str, Any],
    new_transcript_text: str,
    settings: Settings,
    client: Any | None = None,
) -> dict[str, Any]:
    """Merge new transcript lines into an existing MoM JSON, chunking new text only if needed."""
    openai_client = _get_client(settings, client)
    limit = max(1, settings.max_transcript_chars)
    if len(new_transcript_text) > limit:
        new_mom = make_summary(new_transcript_text, settings, client=openai_client)
        merged_input = (
            f"Existing summary JSON:\n{json.dumps(existing_summary)}\n\n"
            f"New summary JSON from later discussion:\n{json.dumps(new_mom)}"
        )
    else:
        merged_input = (
            f"Existing summary JSON:\n{json.dumps(existing_summary)}\n\n"
            f"New transcript lines:\n{new_transcript_text}"
        )
    return _call_summary_json(
        merged_input,
        settings,
        openai_client,
        system_prompt=_UPDATE_SUMMARY_SYSTEM_PROMPT,
    )
