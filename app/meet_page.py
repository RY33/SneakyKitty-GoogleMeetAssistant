# Handles all Playwright interactions with the Google Meet web page.

import asyncio
from collections.abc import AsyncIterator
import logging
from pathlib import Path
import time
from playwright.async_api import BrowserContext, Page, Playwright

logger = logging.getLogger(__name__)

# Google Meet selectors are grouped here so UI updates are easy to fix.
MIC_OFF_SELECTOR = 'button[aria-label*="Turn off microphone" i], div[role="button"][aria-label*="Turn off microphone" i]'
CAM_OFF_SELECTOR = 'button[aria-label*="Turn off camera" i], div[role="button"][aria-label*="Turn off camera" i]'
JOIN_SELECTOR = 'button:has-text("Ask to join"), button:has-text("Join now")'
IN_MEETING_SELECTOR = 'button[aria-label*="Leave call" i]'
CAPTIONS_OFF_INDICATOR = 'button[aria-label*="Turn off captions" i], [role="button"][aria-label*="Turn off captions" i]'
CAPTIONS_ON_BUTTON = 'button[aria-label*="Turn on captions" i], [role="button"][aria-label*="Turn on captions" i]'
CAPTION_SETTINGS_BUTTON = 'button[aria-label*="Caption settings" i]'
CAPTION_LANGUAGE_OPTION = (
    '[role="option"]:has-text("{lang}"), [role="menuitemradio"]:has-text("{lang}")'
)
CAPTION_REGION_SELECTOR = (
    '[role="region"][aria-label*="Captions" i], div[aria-label="Captions"], .a4cQT'
)
_CAPTION_CHROME_LINES = {
    "settings",
    "open caption settings",
    "caption settings",
    "jump to the bottom",
    "arrow_downward",
    "closed captions",
    "turn off captions",
    "format_size",
    "language",
}
CHAT_TOGGLE_BUTTON = 'button[aria-label*="Chat with everyone" i]'
CHAT_INPUT_SELECTOR = 'textarea[aria-label*="Send a message" i], textarea[placeholder*="Send a message" i]'
MEETING_ENDED_TEXTS = (
    "You left the meeting",
    "You've been removed from the meeting",
    "This meeting has ended",
    "Return to home screen",
)


async def launch_browser_context(
    playwright: Playwright,
    profile_dir: Path,
    channel: str,
    headless: bool,
) -> BrowserContext:
    """Open a persistent browser context with automation flags reduced."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, object] = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
        ],
    }
    if channel.strip():
        kwargs["channel"] = channel.strip()
    return await playwright.chromium.launch_persistent_context(**kwargs)  # type: ignore[arg-type]


async def _click_if_visible(page: Page, selector: str, timeout_ms: int = 2000) -> bool:
    """Click the first matching element if it becomes visible within timeout_ms."""
    try:
        locator = page.locator(selector).first
        await locator.wait_for(state="visible", timeout=timeout_ms)
        await locator.click()
        return True
    except Exception:
        return False


async def join_meeting(
    page: Page, meet_link: str, admit_timeout_s: float = 120.0
) -> None:
    """Open Meet, turn off mic and camera, click join, and wait to be admitted."""
    url = meet_link if meet_link.startswith("http") else f"https://{meet_link}"
    await page.goto(url, wait_until="domcontentloaded")
    await page.wait_for_timeout(2000)

    await _click_if_visible(page, MIC_OFF_SELECTOR, timeout_ms=3000)
    await _click_if_visible(page, CAM_OFF_SELECTOR, timeout_ms=3000)

    if not await _click_if_visible(page, JOIN_SELECTOR, timeout_ms=10000):
        raise RuntimeError(
            "Could not find 'Ask to join' or 'Join now' button on Meet page"
        )

    await page.locator(IN_MEETING_SELECTOR).first.wait_for(
        state="visible",
        timeout=int(admit_timeout_s * 1000),
    )
    logger.info("Admitted into meeting")


async def _are_captions_on(page: Page) -> bool:
    """Return True when the 'Turn off captions' toggle is visible."""
    try:
        return await page.locator(CAPTIONS_OFF_INDICATOR).first.is_visible()
    except Exception:
        return False


async def enable_captions(page: Page, language: str) -> None:
    """Turn on Meet live captions and try to select the configured language."""
    try:
        if not await _are_captions_on(page):
            await page.mouse.move(400, 400)
            await _click_if_visible(page, CAPTIONS_ON_BUTTON, timeout_ms=8000)
        if not await _are_captions_on(page):
            await page.keyboard.press("c")
            await page.wait_for_timeout(500)
        if await _are_captions_on(page):
            logger.info("Live captions enabled")
        else:
            logger.warning("Could not verify that live captions are enabled")
        if language and await _click_if_visible(
            page, CAPTION_SETTINGS_BUTTON, timeout_ms=2000
        ):
            lang_selector = CAPTION_LANGUAGE_OPTION.format(lang=language)
            await _click_if_visible(page, lang_selector, timeout_ms=2500)
            await page.keyboard.press("Escape")
    except Exception as exc:
        logger.warning("Could not fully configure captions (%s): %s", language, exc)


def _extract_caption_lines(raw_text: str) -> tuple[str, str] | None:
    """Parse (speaker, text) from caption region text while ignoring Meet UI labels."""
    lines = [
        line.strip()
        for line in raw_text.splitlines()
        if line.strip() and line.strip().lower() not in _CAPTION_CHROME_LINES
    ]
    if len(lines) >= 2:
        return (lines[-2], lines[-1])
    if len(lines) == 1:
        return ("Unknown", lines[0])
    return None


async def read_latest_caption(page: Page) -> tuple[str, str] | None:
    """Extract the most recent (speaker, text) entry from any visible captions region."""
    try:
        regions = await page.locator(CAPTION_REGION_SELECTOR).all()
    except Exception:
        return None

    for region in regions:
        try:
            if not await region.is_visible():
                continue
            parsed = _extract_caption_lines((await region.inner_text()).strip())
            if parsed is not None:
                return parsed
        except Exception:
            continue
    return None


async def is_meeting_ended(page: Page) -> bool:
    """Return True if the Meet tab closed, showed a leave banner, or lost call controls."""
    if page.is_closed():
        return True
    for text in MEETING_ENDED_TEXTS:
        try:
            if await page.get_by_text(text).first.is_visible():
                return True
        except Exception:
            pass
    try:
        return not await page.locator(IN_MEETING_SELECTOR).first.is_visible()
    except Exception:
        return True


async def poll_raw_captions(
    page: Page,
    poll_interval: float = 0.25,
    idle_timeout_s: float = 300.0,
    caption_language: str = "English",
) -> AsyncIterator[tuple[str, str]]:
    """Yield live (speaker, text) snapshots until the meeting ends or goes silent."""
    last_activity = time.monotonic()
    last_retry = last_activity
    while not await is_meeting_ended(page):
        caption = await read_latest_caption(page)
        now = time.monotonic()
        if caption is not None:
            last_activity = now
            yield caption
        elif now - last_activity >= idle_timeout_s:
            logger.info(
                "No captions seen for %.0fs; ending meeting loop", idle_timeout_s
            )
            break
        elif now - last_retry >= 10.0 and not await _are_captions_on(page):
            last_retry = now
            await enable_captions(page, caption_language)
        await asyncio.sleep(poll_interval)


async def send_chat_message(page: Page, message: str) -> None:
    """Open the Meet chat panel if needed, type message, and press Enter."""
    chat_input = page.locator(CHAT_INPUT_SELECTOR).first
    if not await chat_input.is_visible():
        await _click_if_visible(page, CHAT_TOGGLE_BUTTON, timeout_ms=4000)
        await chat_input.wait_for(state="visible", timeout=5000)
    await chat_input.fill(message)
    await chat_input.press("Enter")
