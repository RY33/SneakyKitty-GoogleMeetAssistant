# Loads application settings from .env, validates required keys, and configures logging.

import logging
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """Typed configuration loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_display_name: str = "Kitty Assistant"
    wake_phrases: str = "hey sneakykitty,hello kitty,hellokitty"
    allowed_speakers: str = ""
    browser_channel: str = ""
    bot_profile_dir: Path = Path("./.browser_profile")
    headless: bool = False
    caption_language: str = "English"
    stable_seconds: float = 1.5
    cooldown_seconds: float = 3.0
    command_wait_seconds: float = 3.0
    log_level: str = "INFO"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    owner_name: str = ""
    owner_bio: str = ""
    timezone: str = "Asia/Kolkata"
    database_path: Path = Path("./meet_assistant.db")
    google_client_secret_file: Path = Path("./secrets/client_secret.json")
    google_token_file: Path = Path("./secrets/token.json")
    resend_api_key: str = ""
    resend_from: str = "onboarding@resend.dev"
    mom_recipient_email: str = ""
    clarification_timeout_seconds: float = 60.0
    max_chat_message_chars: int = 500
    context_lines: int = 5
    max_transcript_chars: int = 60000


def parse_csv_list(raw_value: str) -> list[str]:
    """Split a comma-separated setting into clean, non-empty strings."""
    return [item.strip() for item in raw_value.split(",") if item.strip()]


def load_settings() -> Settings:
    """Create and return settings loaded from the environment."""
    return Settings()


def find_missing_settings(settings: Settings) -> list[str]:
    """Return the env var names of required Phase 2 settings that are empty."""
    required = {
        "OPENAI_API_KEY": settings.openai_api_key,
        "OWNER_NAME": settings.owner_name,
        "RESEND_API_KEY": settings.resend_api_key,
        "MOM_RECIPIENT_EMAIL": settings.mom_recipient_email,
    }
    return [name for name, value in required.items() if not value.strip()]


def validate_startup_settings(settings: Settings) -> list[str]:
    """Log and print a clear warning naming any missing required settings."""
    missing = find_missing_settings(settings)
    if missing:
        message = f"Missing required .env settings: {', '.join(missing)}"
        logger.warning(message)
    if not settings.google_token_file.exists():
        note = f"Google Calendar token not found at {settings.google_token_file} (run scripts/google_auth.py)"
        logger.info(note)
    return missing


def configure_logging(level_name: str) -> None:
    """Set up a clean terminal log format for the app."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )
