# Opens a visible persistent browser once so you can sign in to the bot's Google account.

import asyncio
from pathlib import Path
import sys

# Ensure project root is importable when running `python scripts/login_google.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from playwright.async_api import async_playwright

from app.config import load_settings
from app.meet_page import launch_browser_context


async def main() -> None:
    """Open Google sign-in in the bot's persistent browser profile."""
    settings = load_settings()
    print(f"Opening browser profile at: {settings.bot_profile_dir.resolve()}")
    print(
        f"Browser channel: {settings.browser_channel or 'Playwright bundled Chromium'}"
    )

    async with async_playwright() as playwright:
        context = await launch_browser_context(
            playwright,
            settings.bot_profile_dir,
            settings.browser_channel,
            headless=False,
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto("https://accounts.google.com/", wait_until="domcontentloaded")
        print("Sign in to the bot's Google account in the browser window.")
        await asyncio.to_thread(
            input, "Press Enter here after you finish signing in..."
        )
        await context.close()
    print("Login session saved.")


if __name__ == "__main__":
    asyncio.run(main())
