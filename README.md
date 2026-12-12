# SneakyKitty - Google Meet Assistant

A lightweight Python assistant that joins Google Meet calls via Playwright, records live captions to SQLite, wakes on spoken trigger phrases, runs OpenAI tool calls (notes, reminders, Google Calendar scheduling), replies in Meet chat, and emails Minutes of Meeting (MoM) via Resend.

## What It Does

- Joins a Google Meet call with mic and camera off using a persistent browser session.
- Reads live captions, stabilizes each spoken line, and saves the full transcript to SQLite.
- Listens for configurable wake phrases (such as `"Hey sneaky kitty"` or `"Hello kitty"`).
- Replies in Google Meet chat and runs real actions via OpenAI tool calling:
  - Gives an introduction using your configured bio.
  - Saves meeting notes to SQLite.
  - Schedules Google Calendar events and creates popup reminders.
  - Asks short clarification questions in chat and accepts follow-up answers without repeating the wake phrase.
- Generates a structured Minutes of Meeting (MoM) summary at the end of the call (or on demand), posts a short summary in chat, and emails the full MoM via Resend.

## Demo

<!-- Add demo video or GIF link here -->

## How It Works

```mermaid
flowchart LR
    Meet["Google Meet (Playwright)"] --> Captions["captions.py (Stabilizer)"]
    Captions --> Bot["bot.py (Meeting Loop)"]
    Bot --> DB["database.py (SQLite)"]
    Bot --> Wake["wake_word.py"]
    Wake --> Cmd["command_handler.py"]
    Cmd --> LLM["llm.py (OpenAI)"]
    Cmd --> Tools["tools.py"]
    Tools --> Cal["calendar_google.py (Calendar API)"]
    Tools --> DB
    Tools --> Sum["summary.py (MoM)"]
    Bot --> Sum
    Sum --> Resend["email_resend.py (Resend)"]
    Cmd --> Meet
    Sum --> Meet
    API["api.py (FastAPI)"] --> Bot
    API --> DB
    API --> Sum
```

1. **Start a meeting:** Call `POST /meetings` with a Google Meet URL.
2. **Join & enable captions:** Playwright opens Meet with the saved Google login profile, turns off mic/camera, joins the call, and turns on live captions.
3. **Stabilize captions:** `captions.py` waits until a caption line stops changing (`STABLE_SECONDS`), and `bot.py` extracts only newly spoken words (`extract_caption_delta`) so cumulative captions never re-trigger.
4. **Record transcript:** Every stable line is saved to SQLite (`transcript_lines`).
5. **Local wake-word filter:** `wake_word.py` checks locally for `WAKE_PHRASES` (and speaker allowlist / cooldown); normal conversation never calls the LLM.
6. **LLM tool selection:** When triggered (or when a speaker answers a pending clarification question), `command_handler.py` sends the command plus recent transcript context to OpenAI (`llm.py`).
7. **Execute action & reply in chat:** `tools.py` runs the selected tool (Google Calendar, SQLite note/reminder, intro, clarification, or summary) and posts the response in Meet chat (`MAX_CHAT_MESSAGE_CHARS` chunks).
8. **End-of-meeting summary & email:** When the call ends (or when asked to summarize), `summary.py` builds/updates the MoM once, posts a short summary in chat, and emails the full HTML + plain-text MoM via Resend.

## Key Design Decisions

- **Meet captions instead of custom STT:** Reading Google Meet's live captions avoids audio-capture complexity and keeps CPU/memory overhead tiny.
- **Local wake-word gate:** Non-command caption lines are saved to SQLite locally and are never sent to OpenAI, keeping latency and token usage low.
- **SQLite persistence:** Meetings, transcripts, commands, notes, reminders, pending clarifications, and cached MoMs live in a local SQLite database with zero external DB setup.
- **Expiring clarifications:** Follow-up answers from the same speaker work without repeating the wake phrase, and expire automatically after `CLARIFICATION_TIMEOUT_SECONDS`.

## Tech Stack

- **Backend & API:** Python 3.11+, FastAPI, Uvicorn, Pydantic Settings
- **Browser Automation:** Playwright
- **AI & Tool Calling:** OpenAI API
- **Integrations:** Google Calendar API (`google-api-python-client`, `google-auth-oauthlib`), Resend (`resend`)
- **Storage & Testing:** SQLite (`sqlite3`), Pytest, `pytest-asyncio`, HTTPX

## Project Structure

```text
.
├── app/
│   ├── __init__.py          # Package marker for application modules
│   ├── api.py               # FastAPI routes for meetings, transcript, and MoM
│   ├── bot.py               # Meeting loop: captions, wake checks, final summary
│   ├── calendar_google.py   # Google Calendar event & popup reminder helper
│   ├── captions.py          # Caption stabilizer, delta extractor, fake_captions()
│   ├── command_handler.py   # Wake command & clarification routing to tools/chat
│   ├── config.py            # Typed .env settings and logging configuration
│   ├── database.py          # SQLite schema and persistence helpers
│   ├── email_resend.py      # Resend email sender for MoM delivery
│   ├── llm.py               # OpenAI command routing and transcript summarization
│   ├── main.py              # FastAPI app factory and lifespan handler
│   ├── meet_page.py         # Playwright selectors and Google Meet UI actions
│   ├── summary.py           # MoM formatting, chat posting, and email delivery
│   ├── tools.py             # OpenAI tool schemas and action handlers
│   └── wake_word.py         # Wake-phrase regex matching and command extraction
├── scripts/
│   ├── google_auth.py       # One-time Google Calendar OAuth setup script
│   └── login_google.py      # One-time browser sign-in for the bot's Google account
├── tests/
│   ├── test_api.py          # API lifecycle and validation tests
│   ├── test_bot.py          # Caption loop tests using fake_captions()
│   ├── test_captions.py     # Stabilizer and delta extraction tests
│   ├── test_meet_page.py    # Caption DOM parsing tests
│   ├── test_phase2.py       # End-to-end mocked OpenAI, Calendar, and Resend tests
│   └── test_wake_word.py    # Wake-word matching tests
├── .env.example             # Sample environment variables
├── .gitignore               # Ignores secrets, profiles, venv, caches, and DB files
├── README.md                # Project documentation
└── requirements.txt         # Python dependencies
```

## Setup (Windows PowerShell)

**Prerequisites:** Python 3.11+, Google Chrome, and Git. Commands below call `.venv\Scripts\python.exe` directly so PowerShell execution policies do not block you.

```powershell
# 1. Create and populate the virtual environment
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m playwright install chromium

# 2. Create your local .env from the template
Copy-Item .env.example .env

# 3. Sign in once to the bot's Google account for Meet
.venv\Scripts\python.exe scripts/login_google.py

# 4. Authorize Google Calendar once (after saving secrets/client_secret.json)
.venv\Scripts\python.exe scripts/google_auth.py
```

### Credentials Setup

- **OpenAI (`OPENAI_API_KEY`):** Create an API key in the OpenAI Platform dashboard and add it to `.env`.
- **Google Calendar (`secrets/client_secret.json` + `secrets/token.json`):**
  1. In Google Cloud Console, create/select a project and enable the **Google Calendar API**.
  2. Configure the **OAuth consent screen** (External) and add your Google account as a **Test user**.
  3. Create an **OAuth client ID** of type **Desktop app**, download the JSON, and save it as `secrets/client_secret.json`.
  4. Run `.venv\Scripts\python.exe scripts/google_auth.py` and approve Calendar access in the browser.
- **Resend (`RESEND_API_KEY` + `MOM_RECIPIENT_EMAIL`):** Create an API key in your Resend account. On Resend's free tier, keep `RESEND_FROM=onboarding@resend.dev` and set `MOM_RECIPIENT_EMAIL` to the exact email address registered on your Resend account.

## Configuration

| Variable | Purpose | Example |
| --- | --- | --- |
| `BOT_DISPLAY_NAME` | Assistant name used in logs and intros | `Kitty Assistant` |
| `WAKE_PHRASES` | Comma-separated trigger phrases | `hey sneakykitty,hello kitty,hellokitty` |
| `ALLOWED_SPEAKERS` | Optional comma-separated speaker allowlist (empty = anyone) | `` |
| `BROWSER_CHANNEL` | Browser channel (`chrome` or empty for Playwright Chromium) | `chrome` |
| `BOT_PROFILE_DIR` | Persistent Playwright browser profile directory | `./.browser_profile` |
| `HEADLESS` | Run browser headless (`false` recommended for Meet UI) | `false` |
| `CAPTION_LANGUAGE` | Google Meet live caption language | `English` |
| `STABLE_SECONDS` | Wait time before treating a caption line as finished | `1.5` |
| `COOLDOWN_SECONDS` | Minimum seconds between consecutive bot replies | `3` |
| `COMMAND_WAIT_SECONDS` | Wait time for command text after a bare wake phrase | `3` |
| `LOG_LEVEL` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) | `INFO` |
| `OPENAI_API_KEY` | OpenAI secret key for tool calls and summaries | `sk-...` |
| `OPENAI_MODEL` | OpenAI chat model name | `gpt-4o-mini` |
| `OWNER_NAME` | Name of the person the assistant represents | `Alex` |
| `OWNER_BIO` | Short bio used for intro requests | `Backend engineer` |
| `TIMEZONE` | IANA timezone for calendar events and timestamps | `Asia/Kolkata` |
| `DATABASE_PATH` | Path to local SQLite database file | `./meet_assistant.db` |
| `GOOGLE_CLIENT_SECRET_FILE` | Path to Google OAuth client secret JSON | `./secrets/client_secret.json` |
| `GOOGLE_TOKEN_FILE` | Path where Google OAuth token JSON is stored | `./secrets/token.json` |
| `RESEND_API_KEY` | Resend API key for MoM emails | `re_...` |
| `RESEND_FROM` | Sender address for MoM emails | `onboarding@resend.dev` |
| `MOM_RECIPIENT_EMAIL` | Recipient email for MoM delivery | `you@example.com` |
| `CLARIFICATION_TIMEOUT_SECONDS` | Window for a speaker to answer a clarification question | `60` |
| `MAX_CHAT_MESSAGE_CHARS` | Max characters per Meet chat message chunk | `500` |
| `CONTEXT_LINES` | Recent transcript lines included in command prompts | `5` |
| `MAX_TRANSCRIPT_CHARS` | Max transcript characters per summary call before chunking | `60000` |

## Usage

Start the FastAPI server (avoid `--reload` on Windows with Playwright):

```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open Swagger UI at `http://127.0.0.1:8000/docs` or call the endpoints directly:

- `GET /health` — Check server status.
- `POST /meetings` — Join a call (`{"meet_link": "https://meet.google.com/xxx-xxxx-xxx"}`).
- `GET /meetings/{id}` — Check status (`joining`, `in_meeting`, `ended`, `failed`).
- `GET /meetings/{id}/transcript` — View recorded caption lines.
- `GET /meetings/{id}/summary` — Fetch the generated MoM JSON and chat text.
- `POST /meetings/{id}/summarize` — Generate (or return cached) MoM and email it.

### Example Things to Say

- `"Hey sneaky kitty, give me an intro"`
- `"Hello kitty, save a note that we will ship v2 on Friday"`
- `"Hey sneaky kitty, schedule a design review tomorrow at 3 PM for 30 minutes"`
- `"Hello kitty, schedule a sync"` → Bot asks `"What day and time?"` → `"Tomorrow at 4 PM"`
- `"Hey sneaky kitty, remind me at 5 PM today to send the invoice"`
- `"Hello kitty, wrap up and summarize the meeting"`

## Testing

Run the full unit and mocked end-to-end test suite (uses `fake_captions()` in `app/captions.py` with mocked OpenAI, Google Calendar, and Resend):

```powershell
.venv\Scripts\python.exe -m pytest
```

## Limitations & Responsible Use

- **Caption accuracy:** Google Meet's live speech-to-text can mishear names or wake phrases; tune `WAKE_PHRASES`, `STABLE_SECONDS`, and `COMMAND_WAIT_SECONDS` as needed.
- **Meet UI changes:** Google Meet DOM updates can break Playwright selectors (grouped at the top of `app/meet_page.py`).
- **Automated sign-in:** Google may block sign-in on automated browsers; use `scripts/login_google.py` with `BROWSER_CHANNEL=chrome` and `HEADLESS=false`.
- **Single active meeting:** Only one active meeting is supported per server process (`409 Conflict` if another is running).
- **Participant consent:** Always inform all participants that the assistant is joining, transcribing captions, and posting in chat, and only use it in meetings where everyone agrees.

## Roadmap

- Voice replies in Google Meet using Sarvam TTS with in-page audio injection
- Lightweight web UI for starting calls, live transcripts, and MoM viewing
- Cloud deployment support
- Multi-meeting concurrency
