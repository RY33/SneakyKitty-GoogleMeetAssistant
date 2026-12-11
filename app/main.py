# Creates and configures the FastAPI application instance.

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from fastapi import FastAPI

from app.api import router
from app.config import Settings, configure_logging, load_settings


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Cancel any still-running background meeting task when the server stops."""
    yield
    current = getattr(app.state, "current_meeting", None)
    task = current.get("task") if isinstance(current, dict) else None
    if task is not None and not task.done():
        task.cancel()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app with settings and meeting state attached to app.state."""
    resolved = settings or load_settings()
    configure_logging(resolved.log_level)

    application = FastAPI(title="Meet Assistant", lifespan=_lifespan)
    application.state.settings = resolved
    application.state.current_meeting = None
    application.include_router(router)
    return application


app = create_app()
