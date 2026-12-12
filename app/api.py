# Defines HTTP API routes for starting meetings, checking status, transcripts, and MoM.

import asyncio
import json
import re
from typing import Any
import uuid
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, field_validator

from app import database
from app.bot import run_meeting
from app.summary import finalize_meeting_summary

router = APIRouter()

_MEET_LINK_RE = re.compile(
    r"^(?:https?://)?(meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3})/?$", re.IGNORECASE
)
_ACTIVE_STATUSES = {"joining", "in_meeting"}


class StartMeetingRequest(BaseModel):
    """Request body for starting a bot session in a Google Meet call."""

    meet_link: str

    @field_validator("meet_link")
    @classmethod
    def validate_meet_link(cls, value: str) -> str:
        """Ensure meet_link matches meet.google.com/xxx-xxxx-xxx."""
        match = _MEET_LINK_RE.match(value.strip())
        if not match:
            raise ValueError("meet_link must match meet.google.com/xxx-xxxx-xxx")
        return f"https://{match.group(1).lower()}"


class MeetingStatusResponse(BaseModel):
    """Response payload showing a meeting's identifier and lifecycle status."""

    id: str
    status: str


@router.get("/health")
def health_check() -> dict[str, str]:
    """Simple liveness endpoint."""
    return {"status": "ok"}


@router.post("/meetings", response_model=MeetingStatusResponse)
async def start_meeting(
    payload: StartMeetingRequest, request: Request
) -> MeetingStatusResponse:
    """Start the bot in a background task if no other meeting is active."""
    current = getattr(request.app.state, "current_meeting", None)
    if current is not None and current["status"] in _ACTIVE_STATUSES:
        raise HTTPException(status_code=409, detail="A meeting is already active")

    settings = request.app.state.settings
    database.init_db(settings.database_path)
    meeting_id = uuid.uuid4().hex[:8]
    database.create_meeting(
        settings.database_path, meeting_id, payload.meet_link, "joining"
    )

    meeting: dict[str, object] = {
        "id": meeting_id,
        "meet_link": payload.meet_link,
        "status": "joining",
        "task": None,
    }
    request.app.state.current_meeting = meeting

    def update_status(new_status: str) -> None:
        meeting["status"] = new_status
        database.update_meeting_status(settings.database_path, meeting_id, new_status)

    runner = getattr(request.app.state, "meeting_runner", run_meeting)
    if runner is run_meeting:
        coro = runner(payload.meet_link, settings, update_status, meeting_id=meeting_id)
    else:
        coro = runner(payload.meet_link, settings, update_status)
    meeting["task"] = asyncio.create_task(coro)
    return MeetingStatusResponse(id=meeting_id, status="joining")


@router.get("/meetings/{meeting_id}", response_model=MeetingStatusResponse)
def get_meeting_status(meeting_id: str, request: Request) -> MeetingStatusResponse:
    """Return the status of a meeting from memory or SQLite, or 404 if unknown."""
    current = getattr(request.app.state, "current_meeting", None)
    if current is not None and current["id"] == meeting_id:
        return MeetingStatusResponse(
            id=str(current["id"]), status=str(current["status"])
        )

    settings = request.app.state.settings
    row = database.get_meeting(settings.database_path, meeting_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return MeetingStatusResponse(id=str(row["id"]), status=str(row["status"]))


@router.get("/meetings/{meeting_id}/transcript")
def get_meeting_transcript(meeting_id: str, request: Request) -> dict[str, Any]:
    """Return all recorded caption lines for a meeting."""
    settings = request.app.state.settings
    if database.get_meeting(settings.database_path, meeting_id) is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    lines = database.get_transcript(settings.database_path, meeting_id)
    return {"meeting_id": meeting_id, "lines": lines}


@router.get("/meetings/{meeting_id}/summary")
def get_meeting_summary(meeting_id: str, request: Request) -> dict[str, Any]:
    """Return the stored Minutes of Meeting summary if it has been generated."""
    settings = request.app.state.settings
    if database.get_meeting(settings.database_path, meeting_id) is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    saved = database.get_summary(settings.database_path, meeting_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Summary not generated yet")
    return {
        "meeting_id": meeting_id,
        "created_at": saved["created_at"],
        "email_sent": bool(saved["email_sent"]),
        "chat_text": saved["chat_text"],
        "summary": json.loads(str(saved["summary_json"])),
    }


@router.post("/meetings/{meeting_id}/summarize")
async def summarize_meeting_endpoint(
    meeting_id: str, request: Request
) -> dict[str, Any]:
    """Generate (or return cached) MoM summary and email it if not already sent."""
    settings = request.app.state.settings
    if database.get_meeting(settings.database_path, meeting_id) is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return await finalize_meeting_summary(meeting_id, settings)
