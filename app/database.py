# SQLite persistence layer for meetings, transcripts, commands, notes, reminders, and MoM.

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY, meet_link TEXT NOT NULL, status TEXT NOT NULL,
    started_at TEXT NOT NULL, ended_at TEXT
);
CREATE TABLE IF NOT EXISTS transcript_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id TEXT NOT NULL,
    timestamp TEXT NOT NULL, speaker TEXT NOT NULL, text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id TEXT NOT NULL,
    timestamp TEXT NOT NULL, speaker TEXT NOT NULL, text TEXT NOT NULL,
    tool_name TEXT, result TEXT, success INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id TEXT NOT NULL,
    timestamp TEXT NOT NULL, speaker TEXT NOT NULL, text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id TEXT NOT NULL,
    timestamp TEXT NOT NULL, speaker TEXT NOT NULL, text TEXT NOT NULL,
    remind_at_iso TEXT NOT NULL, calendar_event_id TEXT
);
CREATE TABLE IF NOT EXISTS summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL, summary_json TEXT NOT NULL,
    chat_text TEXT NOT NULL, email_sent INTEGER NOT NULL DEFAULT 0,
    last_transcript_id INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pending_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, meeting_id TEXT NOT NULL,
    speaker TEXT NOT NULL, original_request TEXT NOT NULL,
    question TEXT NOT NULL, expires_at TEXT NOT NULL, UNIQUE(meeting_id, speaker)
);
"""


def _utc_now() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path: Path | str) -> sqlite3.Connection:
    """Open a sqlite3 connection with Row dictionary-style access."""
    path = Path(db_path)
    if path.parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def _execute(db_path: Path | str, sql: str, params: tuple[Any, ...] = ()) -> None:
    """Run one write statement inside a transaction and close the connection."""
    with closing(_connect(db_path)) as conn:
        with conn:
            conn.execute(sql, params)


def _fetchone(
    db_path: Path | str, sql: str, params: tuple[Any, ...] = ()
) -> dict[str, Any] | None:
    """Fetch a single row as a dict or return None."""
    with closing(_connect(db_path)) as conn:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None


def _fetchall(
    db_path: Path | str, sql: str, params: tuple[Any, ...] = ()
) -> list[dict[str, Any]]:
    """Fetch all matching rows as a list of dicts."""
    with closing(_connect(db_path)) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def init_db(db_path: Path | str) -> None:
    """Create all SQLite tables if they do not exist yet and apply lightweight migrations."""
    with closing(_connect(db_path)) as conn:
        with conn:
            conn.executescript(_SCHEMA_SQL)
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(summaries)").fetchall()
            }
            if "last_transcript_id" not in columns:
                conn.execute(
                    "ALTER TABLE summaries ADD COLUMN last_transcript_id INTEGER NOT NULL DEFAULT 0"
                )


def create_meeting(
    db_path: Path | str, meeting_id: str, meet_link: str, status: str = "joining"
) -> None:
    """Insert or replace a meeting record when a bot session starts."""
    _execute(
        db_path,
        "INSERT OR REPLACE INTO meetings (id, meet_link, status, started_at, ended_at) VALUES (?, ?, ?, ?, NULL)",
        (meeting_id, meet_link, status, _utc_now()),
    )


def update_meeting_status(db_path: Path | str, meeting_id: str, status: str) -> None:
    """Update a meeting's status and stamp ended_at when it finishes."""
    ended_at = _utc_now() if status in {"ended", "failed"} else None
    _execute(
        db_path,
        "UPDATE meetings SET status = ?, ended_at = COALESCE(?, ended_at) WHERE id = ?",
        (status, ended_at, meeting_id),
    )


def get_meeting(db_path: Path | str, meeting_id: str) -> dict[str, Any] | None:
    """Return one meeting row as a dictionary, or None if not found."""
    return _fetchone(db_path, "SELECT * FROM meetings WHERE id = ?", (meeting_id,))


def save_line(
    db_path: Path | str,
    meeting_id: str,
    speaker: str,
    text: str,
    timestamp: str | None = None,
) -> None:
    """Save one stable caption line to transcript_lines."""
    _execute(
        db_path,
        "INSERT INTO transcript_lines (meeting_id, timestamp, speaker, text) VALUES (?, ?, ?, ?)",
        (meeting_id, timestamp or _utc_now(), speaker, text),
    )


def get_transcript(db_path: Path | str, meeting_id: str) -> list[dict[str, Any]]:
    """Return all transcript lines for a meeting in chronological order."""
    return _fetchall(
        db_path,
        "SELECT id, timestamp, speaker, text FROM transcript_lines WHERE meeting_id = ? ORDER BY id ASC",
        (meeting_id,),
    )


def get_recent_lines(
    db_path: Path | str, meeting_id: str, limit: int
) -> list[dict[str, Any]]:
    """Return the last `limit` transcript lines for a meeting in chronological order."""
    if limit <= 0:
        return []
    rows = _fetchall(
        db_path,
        "SELECT timestamp, speaker, text FROM transcript_lines WHERE meeting_id = ? ORDER BY id DESC LIMIT ?",
        (meeting_id, limit),
    )
    return list(reversed(rows))


def get_speakers(db_path: Path | str, meeting_id: str) -> list[str]:
    """Return distinct speaker names seen in a meeting's captions."""
    rows = _fetchall(
        db_path,
        "SELECT DISTINCT speaker FROM transcript_lines WHERE meeting_id = ? ORDER BY speaker ASC",
        (meeting_id,),
    )
    return [str(r["speaker"]) for r in rows if str(r["speaker"]).strip()]


def save_command(
    db_path: Path | str,
    meeting_id: str,
    speaker: str,
    text: str,
    tool_name: str | None,
    result: str,
    success: bool,
) -> None:
    """Log an executed command, its tool, result, and whether it succeeded."""
    _execute(
        db_path,
        "INSERT INTO commands (meeting_id, timestamp, speaker, text, tool_name, result, success) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (meeting_id, _utc_now(), speaker, text, tool_name, result, 1 if success else 0),
    )


def get_commands(db_path: Path | str, meeting_id: str) -> list[dict[str, Any]]:
    """Return all logged commands for a meeting in chronological order."""
    return _fetchall(
        db_path,
        "SELECT id, timestamp, speaker, text, tool_name, result, success FROM commands WHERE meeting_id = ? ORDER BY id ASC",
        (meeting_id,),
    )


def save_note(db_path: Path | str, meeting_id: str, speaker: str, text: str) -> None:
    """Save a meeting note requested by a participant."""
    _execute(
        db_path,
        "INSERT INTO notes (meeting_id, timestamp, speaker, text) VALUES (?, ?, ?, ?)",
        (meeting_id, _utc_now(), speaker, text),
    )


def save_reminder(
    db_path: Path | str,
    meeting_id: str,
    speaker: str,
    text: str,
    remind_at_iso: str,
    calendar_event_id: str | None = None,
) -> None:
    """Save a reminder and its Google Calendar event id."""
    _execute(
        db_path,
        "INSERT INTO reminders (meeting_id, timestamp, speaker, text, remind_at_iso, calendar_event_id) VALUES (?, ?, ?, ?, ?, ?)",
        (meeting_id, _utc_now(), speaker, text, remind_at_iso, calendar_event_id),
    )


def save_summary(
    db_path: Path | str,
    meeting_id: str,
    summary_json: str,
    chat_text: str,
    email_sent: bool = False,
    last_transcript_id: int = 0,
) -> None:
    """Insert or update the generated MoM summary and transcript watermark for a meeting."""
    _execute(
        db_path,
        """
        INSERT INTO summaries (meeting_id, created_at, summary_json, chat_text, email_sent, last_transcript_id)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(meeting_id) DO UPDATE SET
            created_at = excluded.created_at,
            summary_json = excluded.summary_json,
            chat_text = excluded.chat_text,
            email_sent = excluded.email_sent,
            last_transcript_id = excluded.last_transcript_id
        """,
        (
            meeting_id,
            _utc_now(),
            summary_json,
            chat_text,
            1 if email_sent else 0,
            last_transcript_id,
        ),
    )


def get_summary(db_path: Path | str, meeting_id: str) -> dict[str, Any] | None:
    """Return the stored summary row for a meeting, or None if not generated yet."""
    return _fetchone(
        db_path, "SELECT * FROM summaries WHERE meeting_id = ?", (meeting_id,)
    )


def save_pending_question(
    db_path: Path | str,
    meeting_id: str,
    speaker: str,
    original_request: str,
    question: str,
    expires_at: str,
) -> None:
    """Store or replace the active clarification question for one speaker."""
    _execute(
        db_path,
        "INSERT OR REPLACE INTO pending_questions (meeting_id, speaker, original_request, question, expires_at) VALUES (?, ?, ?, ?, ?)",
        (meeting_id, speaker.strip().lower(), original_request, question, expires_at),
    )


def get_pending_question(
    db_path: Path | str, meeting_id: str, speaker: str
) -> dict[str, Any] | None:
    """Fetch any pending clarification question waiting on a speaker."""
    return _fetchone(
        db_path,
        "SELECT * FROM pending_questions WHERE meeting_id = ? AND speaker = ?",
        (meeting_id, speaker.strip().lower()),
    )


def delete_pending_question(db_path: Path | str, meeting_id: str, speaker: str) -> None:
    """Remove a pending clarification question once answered or expired."""
    _execute(
        db_path,
        "DELETE FROM pending_questions WHERE meeting_id = ? AND speaker = ?",
        (meeting_id, speaker.strip().lower()),
    )
