# Meet Assistant (Phase 1)

A lightweight Python bot that joins a Google Meet call as a participant, reads live captions, listens for a configurable wake phrase (such as `"hey sneakykitty"` or `"hello kitty"`), and posts a fixed acknowledgement in the Meet chat. Everything else is ignored silently.

## How It Works

1. You run `scripts/login_google.py` once to sign into the bot's Google account in a persistent browser profile.
2. You start the FastAPI server (`app/main.py`) and send `POST /meetings` with a Google Meet link.
3. The API validates the `meet.google.com/xxx-xxxx-xxx` format and starts the bot as a background task.
4. Playwright opens the persistent browser profile, turns off the mic and camera, and clicks **Ask to join**.
5. Once admitted, the bot enables live captions and sets the configured caption language.
6. As Meet updates captions live, `captions.py` waits until each line stops changing for `STABLE_SECONDS`.
7. `wake_word.py` checks each stable line (and optionally the next line within `COMMAND_WAIT_SECONDS`) for a wake phrase.
8. When triggered (respecting `ALLOWED_SPEAKERS` and `COOLDOWN_SECONDS`), the bot opens Meet chat and replies `Hi <speaker>, I heard you: <command>`.
9. When the bot is removed, leaves, or captions stop, the browser closes cleanly and the meeting status becomes `ended`.

## File-by-File Guide

- `app/main.py` — Creates the FastAPI app, configures logging, and attaches settings and meeting state to `app.state`.
- `app/api.py` — Exposes `GET /health`, `POST /meetings`, and `GET /meetings/{id}` with Meet URL validation and a single-active-meeting lock (`409`).
- `app/config.py` — Defines the `Settings` class using `pydantic-settings` to load `.env` variables plus small helpers for CSV lists and logging.
- `app/meet_page.py` — Contains all Playwright browser interactions (joining, captions, chat, end detection) with all Meet DOM selectors grouped at the top.
- `app/captions.py` — Turns raw, frequently rewritten caption snapshots into stable `(speaker, text)` lines and provides `fake_captions()` for offline testing.
- `app/wake_word.py` — Case-insensitive, punctuation-tolerant wake-phrase matcher that extracts the trailing command.
- `app/bot.py` — Runs the main meeting loop over any async `(speaker, text)` stream and manages browser lifecycle and error handling.
- `scripts/login_google.py` — Opens a visible browser window using the persistent profile so you can log into the bot's Google account once.
- `tests/` — Pytest suite covering `wake_word.py`, `captions.py`, `bot.py` (using `fake_captions()`), and the FastAPI routes.

## Setup & Run (Windows PowerShell)

Call `.venv\Scripts\python.exe` directly so PowerShell script-execution policies never block you.

```powershell
# 1. Create and populate .venv (already done if setup ran)
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m playwright install chromium

# 2. Configure .env (copy .env.example if needed)
Copy-Item .env.example .env

# 3. Sign in once to the bot's Google account
.venv\Scripts\python.exe scripts/login_google.py

# 4. Start the FastAPI server (never use --reload on Windows with Playwright)
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second PowerShell terminal, check health and start a meeting:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/meetings `
  -ContentType "application/json" `
  -Body '{"meet_link": "https://meet.google.com/abc-defg-hij"}'
```

Run tests:

```powershell
.venv\Scripts\python.exe -m pytest
```

## Google Sign-In Troubleshooting

`scripts/login_google.py` passes `--disable-blink-features=AutomationControlled` to reduce automation detection, but Google may still block sign-in inside an automated browser:

- Try signing in with a dedicated Google account that has standard password + 2-Step Verification (avoid passkey-only prompts).
- If Google Chrome is installed, set `BROWSER_CHANNEL=chrome` in `.env` so both `login_google.py` and the bot launch Chrome instead of bundled Chromium (note: Chrome and Chromium profiles are not interchangeable; clear `.browser_profile/` if switching).
- If Google blocks the login page directly, sign into a non-sensitive test account or check whether your Google Workspace admin restricts unverified browser sign-ins.

## Known Limitations

- **Caption accuracy**: Google Meet speech-to-text occasionally splits or mishears names/wake phrases; adjust `WAKE_PHRASES`, `STABLE_SECONDS`, and `COMMAND_WAIT_SECONDS` in `.env` as needed.
- **Meet UI changes**: Google Meet updates its DOM regularly. If joining, captions, or chat stop working, update the selector constants at the top of `app/meet_page.py`.
- **Transparency**: Always let meeting participants know when a bot is reading live captions in the call.
