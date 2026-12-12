# API endpoint tests for health, Meet link validation, and single-meeting lock.

import asyncio
import httpx
import pytest

from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_health_and_meeting_lifecycle() -> None:
    app = create_app(Settings())
    gate = asyncio.Event()

    async def fake_runner(meet_link: str, settings: Settings, set_status) -> None:
        set_status("in_meeting")
        await gate.wait()
        set_status("ended")

    app.state.meeting_runner = fake_runner
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        bad = await client.post("/meetings", json={"meet_link": "not-a-meet-link"})
        assert bad.status_code == 422

        started = await client.post(
            "/meetings", json={"meet_link": "meet.google.com/abc-defg-hij"}
        )
        assert started.status_code == 200
        meeting_id = started.json()["id"]

        conflict = await client.post(
            "/meetings", json={"meet_link": "meet.google.com/xyz-abcd-efg"}
        )
        assert conflict.status_code == 409

        await asyncio.sleep(0)
        in_progress = await client.get(f"/meetings/{meeting_id}")
        assert in_progress.status_code == 200
        assert in_progress.json() == {"id": meeting_id, "status": "in_meeting"}

        gate.set()
        await asyncio.sleep(0)
        ended = await client.get(f"/meetings/{meeting_id}")
        assert ended.json() == {"id": meeting_id, "status": "ended"}
