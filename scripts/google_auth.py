# One-time Google OAuth flow to save Calendar credentials into secrets/token.json.

from pathlib import Path
import sys

# Ensure project root is importable when running `python scripts/google_auth.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from google_auth_oauthlib.flow import InstalledAppFlow

from app.calendar_google import CALENDAR_SCOPES
from app.config import load_settings


def main() -> None:
    """Run local OAuth browser login and save token.json for Google Calendar access."""
    settings = load_settings()
    secret_file = settings.google_client_secret_file
    token_file = settings.google_token_file

    if not secret_file.exists():
        print(f"ERROR: Client secret file not found at: {secret_file.resolve()}")
        print(
            "Download your OAuth Desktop Client JSON from Google Cloud Console and save it there."
        )
        sys.exit(1)

    flow = InstalledAppFlow.from_client_secrets_file(str(secret_file), CALENDAR_SCOPES)
    creds = flow.run_local_server(port=0)
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(creds.to_json(), encoding="utf-8")
    print(f"Saved Google Calendar token to: {token_file.resolve()}")


if __name__ == "__main__":
    main()
