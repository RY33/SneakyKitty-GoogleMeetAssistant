# Unit tests for wake-word detection and command extraction.

from app.wake_word import extract_command

DEFAULT_PHRASES = ["hey sneakykitty", "hello kitty", "hellokitty"]


def test_extracts_command_case_insensitive_and_hyphen_tolerant() -> None:
    assert (
        extract_command("Hey, Sneaky-Kitty! What time is it?", DEFAULT_PHRASES)
        == "What time is it?"
    )
    assert (
        extract_command("HELLO KITTY summarize the call", DEFAULT_PHRASES)
        == "summarize the call"
    )
    assert (
        extract_command("HelloKitty: check status", DEFAULT_PHRASES) == "check status"
    )


def test_handles_common_mistranscriptions() -> None:
    assert (
        extract_command("hey sneaky kiddy open the agenda", DEFAULT_PHRASES)
        == "open the agenda"
    )
    assert (
        extract_command("Hey sneaky kitty, list action items", DEFAULT_PHRASES)
        == "list action items"
    )
    assert (
        extract_command("hello kiddy what is next", DEFAULT_PHRASES) == "what is next"
    )
    assert (
        extract_command("Hey Katie, are you there?", ["hey kitty"]) == "are you there?"
    )
    assert (
        extract_command("Hi Katie, can you hear me?", ["hi kitty"])
        == "can you hear me?"
    )


def test_returns_empty_string_when_wake_phrase_has_no_command() -> None:
    assert extract_command("Hey sneaky kitty", DEFAULT_PHRASES) == ""
    assert extract_command("Hello kitty.", DEFAULT_PHRASES) == ""


def test_returns_none_when_no_wake_phrase_present() -> None:
    assert extract_command("Can everyone hear me?", DEFAULT_PHRASES) is None
    assert extract_command("   ", DEFAULT_PHRASES) is None
