# Unit tests for Meet caption parsing and visible-region selection.

import pytest

from app.meet_page import read_latest_caption


class _FakeRegion:
    def __init__(self, visible: bool, text: str) -> None:
        self._visible = visible
        self._text = text

    async def is_visible(self) -> bool:
        return self._visible

    async def inner_text(self) -> str:
        return self._text


class _FakeLocator:
    def __init__(self, regions: list[_FakeRegion]) -> None:
        self._regions = regions

    async def all(self) -> list[_FakeRegion]:
        return self._regions


class _FakePage:
    def __init__(self, regions: list[_FakeRegion]) -> None:
        self._regions = regions

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self._regions)


@pytest.mark.asyncio
async def test_read_latest_caption_skips_hidden_regions_and_ui_chrome() -> None:
    page = _FakePage(
        [
            _FakeRegion(visible=False, text="Hidden\nOld text"),
            _FakeRegion(visible=True, text="settings\nOpen caption settings"),
            _FakeRegion(
                visible=True,
                text="settings\nOpen caption settings\nAlex Rivera\nHello kitty\nJump to the bottom",
            ),
        ]
    )

    result = await read_latest_caption(page)  # type: ignore[arg-type]
    assert result == ("Alex Rivera", "Hello kitty")
