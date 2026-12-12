# End-to-end bot tests using fake_captions() without launching Google Meet.

import pytest

from app.bot import process_captions
from app.captions import fake_captions
from app.config import Settings


@pytest.mark.asyncio
async def test_bot_replies_only_when_triggered() -> None:
    replies: list[str] = []

    async def fake_send(message: str) -> None:
        replies.append(message)

    settings = Settings(
        wake_phrases="hey sneakykitty,hello kitty,hellokitty",
        allowed_speakers="",
        cooldown_seconds=0.0,
        command_wait_seconds=0.5,
    )
    lines = [
        ("Alex", "Good morning everyone"),
        ("Alex", "Hey sneaky kitty, what is the status?"),
        ("Sam", "hello kitty"),
        ("Sam", "summarize the action items"),
        ("Jordan", "Sounds good, thanks!"),
    ]

    await process_captions(
        fake_captions(lines, delay_seconds=0.01), fake_send, settings
    )
    assert replies == [
        "Hi Alex, I heard you: what is the status?",
        "Hi Sam, I heard you: summarize the action items",
    ]


@pytest.mark.asyncio
async def test_bot_respects_allowed_speakers_and_cooldown() -> None:
    replies: list[str] = []

    async def fake_send(message: str) -> None:
        replies.append(message)

    settings = Settings(
        wake_phrases="hello kitty",
        allowed_speakers="Alex",
        cooldown_seconds=5.0,
        command_wait_seconds=0.2,
    )
    lines = [
        ("Sam", "hello kitty ignored speaker"),
        ("Alex", "hello kitty first command"),
        ("Alex", "hello kitty blocked by cooldown"),
    ]

    await process_captions(
        fake_captions(lines, delay_seconds=0.01), fake_send, settings
    )
    assert replies == ["Hi Alex, I heard you: first command"]


@pytest.mark.asyncio
async def test_bot_survives_reply_failure() -> None:
    attempts = 0

    async def flaky_send(message: str) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("chat box closed")

    settings = Settings(wake_phrases="hello kitty", cooldown_seconds=0.0)
    lines = [
        ("Alex", "hello kitty first"),
        ("Alex", "hello kitty second"),
    ]

    await process_captions(
        fake_captions(lines, delay_seconds=0.01), flaky_send, settings
    )
    assert attempts == 2


@pytest.mark.asyncio
async def test_bot_does_not_retrigger_on_cumulative_meet_captions() -> None:
    replies: list[str] = []

    async def fake_send(message: str) -> None:
        replies.append(message)

    settings = Settings(
        wake_phrases="hey sneakykitty,hello kitty,hellokitty,hi kitty",
        allowed_speakers="",
        cooldown_seconds=0.0,
    )
    lines = [
        ("Alex Rivera", "Hi good morning everyone."),
        ("Alex Rivera", "Hi good morning everyone. Hello Kitty are you there?"),
        (
            "Alex Rivera",
            "Hi good morning everyone. Hello Kitty are you there? Alex is there anything else you want to share?",
        ),
        (
            "Alex Rivera",
            "Hi good morning everyone. Hello Kitty are you there? Alex is there anything else you want to share? Hi kitty what is next?",
        ),
    ]

    await process_captions(
        fake_captions(lines, delay_seconds=0.01), fake_send, settings
    )
    assert replies == [
        "Hi Alex Rivera, I heard you: are you there?",
        "Hi Alex Rivera, I heard you: what is next?",
    ]
