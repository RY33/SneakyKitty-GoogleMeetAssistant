# Phase 2 tests with OpenAI, Google Calendar, and Resend mocked.

import asyncio
from pathlib import Path
from types import SimpleNamespace
import httpx
import pytest

from app import database
from app.bot import run_meeting_session
from app.captions import fake_captions
from app.config import Settings
from app.llm import make_summary
from app.main import create_app


def _make_tool_response(name: str, arguments_json: str) -> SimpleNamespace:
    """Build a fake OpenAI ChatCompletion response containing one tool call."""
    call = SimpleNamespace(
        function=SimpleNamespace(name=name, arguments=arguments_json)
    )
    return SimpleNamespace(
        choices=[
            SimpleNamespace(message=SimpleNamespace(tool_calls=[call], content=None))
        ]
    )


def _make_text_response(content: str) -> SimpleNamespace:
    """Build a fake OpenAI ChatCompletion response containing plain text."""
    return SimpleNamespace(
        choices=[
            SimpleNamespace(message=SimpleNamespace(tool_calls=None, content=content))
        ]
    )


class _FakeCompletions:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._handler(kwargs)


def _fake_openai_client(handler) -> SimpleNamespace:
    completions = _FakeCompletions(handler)
    return SimpleNamespace(
        chat=SimpleNamespace(completions=completions), completions=completions
    )


def _base_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        bot_display_name="Kitty Assistant",
        wake_phrases="hey sneakykitty,hello kitty,hellokitty",
        owner_name="Alex",
        owner_bio="Backend engineer building AI tools.",
        timezone="Asia/Kolkata",
        database_path=tmp_path / "test.db",
        openai_api_key="sk-test",
        resend_api_key="re_test",
        resend_from="onboarding@resend.dev",
        mom_recipient_email="owner@example.com",
        cooldown_seconds=0.0,
        command_wait_seconds=0.1,
        clarification_timeout_seconds=60.0,
        max_chat_message_chars=120,
        context_lines=5,
        max_transcript_chars=5000,
    )
    defaults.update(overrides)
    return Settings(**defaults)


@pytest.mark.asyncio
async def test_wake_phrase_tools_memory_and_no_llm_for_normal_lines(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _base_settings(tmp_path)
    database.init_db(settings.database_path)
    database.create_meeting(
        settings.database_path,
        "m1",
        "https://meet.google.com/abc-defg-hij",
        "in_meeting",
    )

    calendar_calls: list[dict] = []
    emails_sent: list[dict] = []

    def fake_calendar(**kwargs):
        calendar_calls.append(kwargs)
        return {
            "id": f"evt_{len(calendar_calls)}",
            "html_link": "",
            "title": kwargs["title"],
            "start_iso": kwargs["start_iso"],
        }

    def fake_email(api_key, from_email, to_email, subject, html_body, text_body):
        emails_sent.append(
            {"to": to_email, "subject": subject, "html": html_body, "text": text_body}
        )
        return "email_1"

    monkeypatch.setattr("app.calendar_google.create_calendar_event", fake_calendar)

    def llm_handler(kwargs):
        if kwargs.get("response_format") == {"type": "json_object"}:
            return _make_text_response(
                '{"summary":"Sprint sync covered v2 launch.","key_points":["Ship v2 Friday"],'
                '"decisions":["Launch v2"],"action_items":[{"owner":"Alex","task":"Send invoice","deadline":"5 PM"}]}'
            )
        request_text = kwargs["messages"][-1]["content"].split("Request:")[-1]
        if "give me an intro" in request_text:
            return _make_tool_response("give_intro", "{}")
        if "save a note" in request_text:
            return _make_tool_response("save_note", '{"text":"Ship v2 on Friday"}')
        if "schedule" in request_text:
            return _make_tool_response(
                "schedule_meeting",
                '{"title":"Design Review","start_iso":"2026-12-12T15:00:00","duration_minutes":30}',
            )
        return _make_tool_response(
            "add_reminder",
            '{"text":"Send invoice","remind_at_iso":"2026-12-11T17:00:00"}',
        )

    client = _fake_openai_client(llm_handler)
    replies: list[str] = []

    async def fake_send(msg: str) -> None:
        replies.append(msg)

    lines = [
        ("Alex", "Morning everyone, let us begin."),
        ("Alex", "Just chatting about lunch today."),
        ("Sam", "Hey sneaky kitty, give me an intro"),
        ("Alex", "Hey sneaky kitty, save a note to ship v2 on Friday"),
        ("Sam", "Hello kitty, schedule design review tomorrow at 3 PM"),
        ("Alex", "Hello kitty, remind me to send invoice at 5 PM"),
    ]
    await run_meeting_session(
        "m1",
        fake_captions(lines, delay_seconds=0.0),
        fake_send,
        settings,
        llm_client=client,
        email_fn=fake_email,
    )

    # 4 commands + 1 end-of-meeting summary = 5 LLM calls (normal lines did not call LLM).
    assert len(client.completions.calls) == 5
    assert len(database.get_transcript(settings.database_path, "m1")) == 6
    assert len(database.get_commands(settings.database_path, "m1")) == 4
    assert len(calendar_calls) == 2
    assert len(emails_sent) == 1
    assert (
        "generated automatically from live captions" in emails_sent[0]["text"].lower()
    )
    assert "save_note" in emails_sent[0]["text"]
    assert any("Backend engineer building AI tools." in r for r in replies)


@pytest.mark.asyncio
async def test_clarification_followup_answered_and_expired_dropped(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _base_settings(tmp_path, clarification_timeout_seconds=0.25)
    database.init_db(settings.database_path)
    database.create_meeting(
        settings.database_path,
        "m2",
        "https://meet.google.com/abc-defg-hij",
        "in_meeting",
    )
    monkeypatch.setattr(
        "app.calendar_google.create_calendar_event",
        lambda **kw: {
            "id": "e1",
            "html_link": "",
            "title": kw["title"],
            "start_iso": kw["start_iso"],
        },
    )

    def llm_handler(kwargs):
        if kwargs.get("response_format") == {"type": "json_object"}:
            return _make_text_response(
                '{"summary":"Short call.","key_points":[],"decisions":[],"action_items":[]}'
            )
        user_msg = kwargs["messages"][-1]["content"]
        if "Speaker answered: Tomorrow at 3 PM" in user_msg:
            return _make_tool_response(
                "schedule_meeting",
                '{"title":"Design Review","start_iso":"2026-12-12T15:00:00","duration_minutes":30}',
            )
        return _make_tool_response(
            "ask_clarification", '{"question":"What time should I schedule it?"}'
        )

    client = _fake_openai_client(llm_handler)
    replies: list[str] = []

    async def fake_send(msg: str) -> None:
        replies.append(msg)

    async def timed_stream():
        yield ("Sam", "Hello kitty, schedule a design review")
        yield ("Alex", "unrelated side comment")
        yield ("Sam", "Tomorrow at 3 PM")
        yield ("Sam", "Hello kitty, schedule another sync")
        await asyncio.sleep(0.35)
        yield ("Sam", "At 6 PM")

    await run_meeting_session(
        "m2",
        timed_stream(),
        fake_send,
        settings,
        llm_client=client,
        email_fn=lambda *a: "e1",
    )
    assert "What time should I schedule it?" in replies
    assert any("Scheduled 'Design Review'" in r for r in replies)
    # "At 6 PM" arrived after expiry, so it was dropped silently (2nd ask_clarification + 1 summary = 4 LLM calls total).
    assert len(client.completions.calls) == 4


@pytest.mark.asyncio
async def test_cannot_do_and_failures_do_not_crash_and_summary_sent_once(
    tmp_path: Path,
) -> None:
    settings = _base_settings(tmp_path)
    database.init_db(settings.database_path)
    database.create_meeting(
        settings.database_path,
        "m3",
        "https://meet.google.com/abc-defg-hij",
        "in_meeting",
    )

    email_count = 0
    summary_llm_count = 0

    def fake_email(*args):
        nonlocal email_count
        email_count += 1
        return f"email_{email_count}"

    def llm_handler(kwargs):
        nonlocal summary_llm_count
        if kwargs.get("response_format") == {"type": "json_object"}:
            summary_llm_count += 1
            return _make_text_response(
                '{"summary":"Team discussed pizza and notes.","key_points":["Note saved"],"decisions":[],"action_items":[]}'
            )
        request_text = kwargs["messages"][-1]["content"].split("Request:")[-1]
        if "order pizza" in request_text:
            return _make_tool_response(
                "cannot_do",
                '{"reason":"I cannot order food, only take notes, reminders, and calendar events."}',
            )
        if "break now" in request_text:
            raise RuntimeError("Simulated OpenAI outage")
        if "summarize" in request_text:
            return _make_tool_response("summarize_meeting", "{}")
        return _make_tool_response("save_note", '{"text":"All good"}')

    client = _fake_openai_client(llm_handler)
    replies: list[str] = []

    async def fake_send(msg: str) -> None:
        replies.append(msg)

    lines = [
        ("Sam", "Hello kitty, order pizza"),
        ("Sam", "Hello kitty, break now"),
        ("Sam", "Hello kitty, save note all good"),
        ("Sam", "Hello kitty, summarize the meeting"),
        ("Sam", "Hello kitty, summarize again"),
    ]
    await run_meeting_session(
        "m3",
        fake_captions(lines, delay_seconds=0.0),
        fake_send,
        settings,
        llm_client=client,
        email_fn=fake_email,
    )

    assert any("cannot order food" in r.lower() for r in replies)
    assert any("couldn't complete that right now" in r.lower() for r in replies)
    assert any("Saved note: All good" in r for r in replies)
    assert any(
        "paste it here in chat, and send it to your email" in r.lower() for r in replies
    )
    # 1st summarize + 2nd summarize (new line) = 2; end-of-meeting has no new lines so it reuses cache.
    assert summary_llm_count == 2
    assert email_count == 2
    assert sum(1 for r in replies if "Meeting Summary:" in r) >= 3


@pytest.mark.asyncio
async def test_incremental_summary_merges_new_lines_and_skips_when_unchanged(
    tmp_path: Path,
) -> None:
    from app.summary import finalize_meeting_summary

    settings = _base_settings(tmp_path)
    database.init_db(settings.database_path)
    database.create_meeting(
        settings.database_path,
        "m5",
        "https://meet.google.com/abc-defg-hij",
        "in_meeting",
    )

    summary_prompts: list[str] = []
    emails: list[str] = []

    def fake_email(api_key, from_email, to_email, subject, html_body, text_body):
        emails.append(text_body)
        return f"email_{len(emails)}"

    def llm_handler(kwargs):
        if kwargs.get("response_format") == {"type": "json_object"}:
            prompt = kwargs["messages"][-1]["content"]
            summary_prompts.append(prompt)
            if "Existing summary JSON:" in prompt:
                return _make_text_response(
                    '{"summary":"Picked Spring Boot and planned Monday testing.","key_points":["Use Spring Boot","Start testing Monday"],"decisions":["Spring Boot chosen"],"action_items":[]}'
                )
            return _make_text_response(
                '{"summary":"Discussed Spring Boot vs PHP.","key_points":["Spring Boot vs PHP"],"decisions":[],"action_items":[]}'
            )
        return _make_tool_response("summarize_meeting", "{}")

    client = _fake_openai_client(llm_handler)
    replies: list[str] = []

    async def fake_send(msg: str) -> None:
        replies.append(msg)

    async def stream():
        yield ("Alex", "We compared Spring Boot and PHP.")
        yield ("Alex", "Hello kitty, summarize the meeting")
        # Pause briefly so 1st summary completes, then add new discussion later in the same call.
        await asyncio.sleep(0.05)
        yield ("Sam", "Let us start Spring Boot testing on Monday.")
        yield ("Alex", "Hello kitty, summarize again")

    await run_meeting_session(
        "m5", stream(), fake_send, settings, llm_client=client, email_fn=fake_email
    )

    assert len(summary_prompts) == 2
    assert "We compared Spring Boot and PHP." in summary_prompts[0]
    assert "Existing summary JSON:" in summary_prompts[1]
    assert "Discussed Spring Boot vs PHP." in summary_prompts[1]
    assert "Let us start Spring Boot testing on Monday." in summary_prompts[1]
    assert "We compared Spring Boot and PHP." not in summary_prompts[1]
    assert len(emails) == 2
    assert "Picked Spring Boot and planned Monday testing." in emails[-1]

    # Calling finalize again with no new lines reuses cached summary without extra LLM or email calls.
    cached = await finalize_meeting_summary(
        "m5", settings, llm_client=client, email_fn=fake_email
    )
    assert len(summary_prompts) == 2
    assert len(emails) == 2
    assert cached["summary"]["decisions"] == ["Spring Boot chosen"]


@pytest.mark.asyncio
async def test_tool_acknowledgments_and_email_failure_notice(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _base_settings(tmp_path)
    database.init_db(settings.database_path)
    database.create_meeting(
        settings.database_path,
        "m4",
        "https://meet.google.com/abc-defg-hij",
        "in_meeting",
    )
    monkeypatch.setattr(
        "app.calendar_google.create_calendar_event",
        lambda **kw: {
            "id": "e1",
            "html_link": "",
            "title": kw["title"],
            "start_iso": kw["start_iso"],
        },
    )

    def broken_email(*args):
        raise RuntimeError("Resend sandbox blocked")

    def llm_handler(kwargs):
        if kwargs.get("response_format") == {"type": "json_object"}:
            return _make_text_response(
                '{"summary":"Short sync.","key_points":[],"decisions":[],"action_items":[]}'
            )
        req = kwargs["messages"][-1]["content"].split("Request:")[-1]
        if "schedule" in req:
            return _make_tool_response(
                "schedule_meeting",
                '{"title":"Sync","start_iso":"2026-12-12T10:00:00","duration_minutes":30}',
            )
        return _make_tool_response("summarize_meeting", "{}")

    replies: list[str] = []

    async def fake_send(msg: str) -> None:
        replies.append(msg)

    lines = [
        ("Alex", "Hello kitty, schedule sync tomorrow at 10 AM"),
        ("Alex", "Hello kitty, summarize and send to my email"),
    ]
    await run_meeting_session(
        "m4",
        fake_captions(lines, delay_seconds=0.0),
        fake_send,
        settings,
        llm_client=_fake_openai_client(llm_handler),
        email_fn=broken_email,
    )

    assert any("schedule 'Sync' on Google Calendar" in r for r in replies)
    assert any("paste it here in chat, and send it to your email" in r for r in replies)
    assert any("couldn't send the summary email right now" in r for r in replies)


def test_long_transcript_chunks_only_when_above_limit(tmp_path: Path) -> None:
    settings = _base_settings(tmp_path, max_transcript_chars=100)
    calls = 0

    def llm_handler(kwargs):
        nonlocal calls
        calls += 1
        return _make_text_response(
            '{"summary":"Merged summary.","key_points":["Point"],"decisions":[],"action_items":[]}'
        )

    client = _fake_openai_client(llm_handler)
    long_text = "\n".join(
        f"Alex: Line number {i} discussing rollout details" for i in range(10)
    )
    result = make_summary(long_text, settings, client=client)
    assert result["summary"] == "Merged summary."
    assert calls > 1


@pytest.mark.asyncio
async def test_scripted_demo_meeting_with_default_fake_captions(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _base_settings(tmp_path)
    database.init_db(settings.database_path)
    database.create_meeting(
        settings.database_path,
        "demo",
        "https://meet.google.com/abc-defg-hij",
        "in_meeting",
    )
    monkeypatch.setattr(
        "app.calendar_google.create_calendar_event",
        lambda **kw: {
            "id": "evt_demo",
            "html_link": "",
            "title": kw["title"],
            "start_iso": kw["start_iso"],
        },
    )

    def llm_handler(kwargs):
        if kwargs.get("response_format") == {"type": "json_object"}:
            return _make_text_response(
                '{"summary":"Demo sprint sync completed.","key_points":["Ship v2"],"decisions":["Design review"],"action_items":[]}'
            )
        request_text = kwargs["messages"][-1]["content"].split("Request:")[-1]
        if "give me an intro" in request_text:
            return _make_tool_response("give_intro", "{}")
        if "save a note" in request_text:
            return _make_tool_response("save_note", '{"text":"Ship v2 on Friday"}')
        if "Speaker answered:" in request_text:
            return _make_tool_response(
                "schedule_meeting",
                '{"title":"Design Review","start_iso":"2026-12-12T15:00:00","duration_minutes":30}',
            )
        if "schedule a design review" in request_text:
            return _make_tool_response(
                "ask_clarification", '{"question":"What day and time?"}'
            )
        if "remind me" in request_text:
            return _make_tool_response(
                "add_reminder",
                '{"text":"Send the invoice","remind_at_iso":"2026-12-11T17:00:00"}',
            )
        if "order pizza" in request_text:
            return _make_tool_response("cannot_do", '{"reason":"I cannot order food."}')
        return _make_tool_response("summarize_meeting", "{}")

    replies: list[str] = []

    async def fake_send(msg: str) -> None:
        replies.append(msg)

    await run_meeting_session(
        "demo",
        fake_captions(delay_seconds=0.0),
        fake_send,
        settings,
        llm_client=_fake_openai_client(llm_handler),
        email_fn=lambda *a: "demo_email",
    )
    assert any("Demo sprint sync completed." in r for r in replies)


@pytest.mark.asyncio
async def test_api_transcript_and_summary_routes(tmp_path: Path, monkeypatch) -> None:
    settings = _base_settings(tmp_path)
    app = create_app(settings)
    database.create_meeting(
        settings.database_path, "api1", "https://meet.google.com/abc-defg-hij", "ended"
    )
    database.save_line(settings.database_path, "api1", "Alex", "Let us ship tomorrow.")

    monkeypatch.setattr(
        "app.summary.make_summary",
        lambda text, _s, _c=None: {
            "summary": "Ship tomorrow.",
            "key_points": ["Ship"],
            "decisions": [],
            "action_items": [],
        },
    )
    monkeypatch.setattr("app.email_resend.send_mom_email", lambda *a: "email_api")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        tr = await client.get("/meetings/api1/transcript")
        assert tr.status_code == 200
        assert tr.json()["lines"][0]["text"] == "Let us ship tomorrow."

        missing = await client.get("/meetings/api1/summary")
        assert missing.status_code == 404

        created = await client.post("/meetings/api1/summarize")
        assert created.status_code == 200
        assert created.json()["email_sent"] is True

        fetched = await client.get("/meetings/api1/summary")
        assert fetched.status_code == 200
        assert fetched.json()["summary"]["summary"] == "Ship tomorrow."
