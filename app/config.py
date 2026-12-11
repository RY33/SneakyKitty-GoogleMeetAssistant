# Loads application settings from .env and configures readable terminal logging.

import logging
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    host: str = "127.0.0.1"
    port: int = 8000


def parse_csv_list(raw_value: str) -> list[str]:
    """Split a comma-separated setting into clean, non-empty strings."""
    return [item.strip() for item in raw_value.split(",") if item.strip()]


def load_settings() -> Settings:
    """Create and return settings loaded from the environment."""
    return Settings()


def configure_logging(level_name: str) -> None:
    """Set up a clean terminal log format for the app."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )
