# Creates Google Calendar events and popup reminders using saved OAuth credentials.

from datetime import datetime, timedelta
import logging
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

logger = logging.getLogger(__name__)
CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar.events"]


def _load_credentials(token_file: Path) -> Credentials:
    """Load OAuth credentials from token_file and refresh them if expired."""
    if not token_file.exists():
        raise RuntimeError(
            f"Google Calendar token missing at {token_file}. Run scripts/google_auth.py first."
        )

    creds = Credentials.from_authorized_user_file(str(token_file), CALENDAR_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_file.write_text(creds.to_json(), encoding="utf-8")
        logger.info("Refreshed Google Calendar OAuth token")
    if not creds.valid:
        raise RuntimeError(
            "Google Calendar credentials are invalid. Re-run scripts/google_auth.py."
        )
    return creds


def _parse_start_time(start_iso: str, timezone_name: str) -> datetime:
    """Parse an ISO-8601 timestamp and attach timezone_name if it has no offset."""
    parsed = datetime.fromisoformat(start_iso.strip())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed


def create_calendar_event(
    token_file: Path,
    title: str,
    start_iso: str,
    duration_minutes: int,
    timezone_name: str,
    attendee_emails: list[str] | None = None,
    description: str = "",
    popup_reminder_minutes: int | None = None,
    service: Any | None = None,
) -> dict[str, str]:
    """Insert an event into the primary Google Calendar and return its id and link."""
    start_dt = _parse_start_time(start_iso, timezone_name)
    end_dt = start_dt + timedelta(minutes=max(1, duration_minutes))

    body: dict[str, Any] = {
        "summary": title,
        "start": {"dateTime": start_dt.isoformat(), "timeZone": timezone_name},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": timezone_name},
    }
    if description:
        body["description"] = description
    if attendee_emails:
        body["attendees"] = [
            {"email": email.strip()} for email in attendee_emails if email.strip()
        ]
    if popup_reminder_minutes is not None:
        body["reminders"] = {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": popup_reminder_minutes}],
        }

    calendar_service = service or build(
        "calendar", "v3", credentials=_load_credentials(token_file)
    )
    created = (
        calendar_service.events().insert(calendarId="primary", body=body).execute()
    )
    logger.info("Created Google Calendar event: %s (%s)", title, start_dt.isoformat())
    return {
        "id": str(created.get("id", "")),
        "html_link": str(created.get("htmlLink", "")),
        "title": title,
        "start_iso": start_dt.isoformat(),
    }
