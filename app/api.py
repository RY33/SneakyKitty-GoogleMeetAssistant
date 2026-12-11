# Defines the HTTP API routes for health checks and managing a single active meeting.

import asyncio
import re
import uuid
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, field_validator

from app.bot import run_meeting

router = APIRouter()

_MEET_LINK_RE = re.compile(r"^(?:https?://)?(meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3})/?$", re.IGNORECASE)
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
async def start_meeting(payload: StartMeetingRequest, request: Request) -> MeetingStatusResponse:
    """Start the bot in a background task if no other meeting is active."""
    current = getattr(request.app.state, "current_meeting", None)
    if current is not None and current["status"] in _ACTIVE_STATUSES:
        raise HTTPException(status_code=409, detail="A meeting is already active")

    meeting_id = uuid.uuid4().hex[:8]
    meeting: dict[str, object] = {
        "id": meeting_id,
        "meet_link": payload.meet_link,
        "status": "joining",
        "task": None,
    }
    request.app.state.current_meeting = meeting

    def update_status(new_status: str) -> None:
        meeting["status"] = new_status

    runner = getattr(request.app.state, "meeting_runner", run_meeting)
    settings = request.app.state.settings
    meeting["task"] = asyncio.create_task(runner(payload.meet_link, settings, update_status))
    return MeetingStatusResponse(id=meeting_id, status="joining")


@router.get("/meetings/{meeting_id}", response_model=MeetingStatusResponse)
def get_meeting_status(meeting_id: str, request: Request) -> MeetingStatusResponse:
    """Return the status of the tracked meeting or 404 if unknown."""
    current = getattr(request.app.state, "current_meeting", None)
    if current is None or current["id"] != meeting_id:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return MeetingStatusResponse(id=str(current["id"]), status=str(current["status"]))
