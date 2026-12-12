# Detects configured wake phrases in caption text and extracts the trailing command.

import re

# Common speech-to-text splits or mis-transcriptions mapped to regex fragments.
_TOKEN_PATTERNS: dict[str, str] = {
    "kitty": r"(?:ki(?:tt|dd)y|katie)",
    "kiddy": r"(?:ki(?:tt|dd)y|katie)",
}


def _expand_phrase_tokens(phrase: str) -> list[str]:
    """Split a wake phrase into words, expanding joined variants like sneakykitty."""
    normalized = (
        phrase.lower()
        .replace("sneakykitty", "sneaky kitty")
        .replace("hellokitty", "hello kitty")
    )
    return [part for part in re.split(r"[\s-]+", normalized.strip()) if part]


def _build_phrase_pattern(phrase: str) -> re.Pattern[str]:
    """Compile a case-insensitive regex tolerant of spaces, hyphens, and kitty/kiddy."""
    tokens = _expand_phrase_tokens(phrase)
    if not tokens:
        return re.compile(r"(?!)")

    parts = [_TOKEN_PATTERNS.get(token, re.escape(token)) for token in tokens]
    # Allow spaces, hyphens, or commas between words (and joined compound words).
    joined = r"[\s,-]*".join(parts)
    return re.compile(rf"\b{joined}\b", re.IGNORECASE)


def extract_command(text: str, wake_phrases: list[str]) -> str | None:
    """Return the command after a wake phrase, '' if none yet, or None if not triggered."""
    if not text.strip():
        return None

    for phrase in wake_phrases:
        match = _build_phrase_pattern(phrase).search(text)
        if match:
            trailing = text[match.end() :].lstrip(" ,:-.!?\t\n")
            return trailing.strip()

    return None
