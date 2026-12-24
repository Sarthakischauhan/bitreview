"""Start garmrr. One process receives jobs, runs the agent and posts reviews."""

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from garmrr.adapters import coordinator
from garmrr.api import jobs
from garmrr.services import jobs as job_runner
from garmrr.services import sandbox
from garmrr.settings import Settings, policy


def check_settings():
    """Refuse to start with settings that would fail, or cost money, on the first pull request."""
    policy()
    sprites = Settings.load().backend == "sprites"
    for wrong, reason in (
        (not coordinator.trusted(os.getenv("COORDINATOR_URL", "")), "Set COORDINATOR_URL to the Worker's HTTPS address"),
        (len(os.getenv("QUEUE_SECRET", "")) < 32, "Set a random QUEUE_SECRET of at least 32 characters"),
        (sprites and not os.getenv("SPRITES_TOKEN"), "SPRITES_TOKEN is required for the sprites backend"),
        (os.getenv("REPO_TOOLS") == "true" and not sprites, "Repository tools require the Sprites backend"),
        (not os.getenv("INSTALLATION_ID", "").strip(),
         "Set INSTALLATION_ID to the installations that may use this host, or * for any"),
        (not 1 <= int(os.getenv("REVIEW_WORKERS", "1")) <= 16, "REVIEW_WORKERS must be between 1 and 16"),
    ):
        if wrong:
            raise RuntimeError(reason)


@asynccontextmanager
async def lifespan(app):
    check_settings()
    app.state.active_jobs = set()
    cleanup = asyncio.create_task(sandbox.cleanup()) if Settings.load().backend == "sprites" else None
    try:
        yield
    finally:
        await job_runner.stop(app.state.active_jobs)
        if cleanup:
            cleanup.cancel()
            await asyncio.gather(cleanup, return_exceptions=True)


def create_app():
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(jobs.router)

    @app.get("/readyz")
    async def ready():
        return {"ok": True}

    return app
