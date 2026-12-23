"""Start garmrr. One process receives events, runs the agent and posts reviews."""

import asyncio
import os
from contextlib import asynccontextmanager, nullcontext

from fastapi import FastAPI, Request, Response

from garmrr.adapters import coordinator
from garmrr.api import jobs, webhook
from garmrr.services import hosted, sandbox
from garmrr.services.worker import pool
from garmrr.settings import Settings, policy


def check_settings():
    """Refuse to start with settings that would fail, or cost money, on the first pull request."""
    policy()
    backend = Settings.load().backend
    if backend == "sprites" and not os.getenv("SPRITES_TOKEN"):
        raise RuntimeError("SPRITES_TOKEN is required for the sprites backend")
    if not hosted.enabled():
        if not os.getenv("WEBHOOK_SECRET"):
            raise RuntimeError("Set WEBHOOK_SECRET, or COORDINATOR_URL when hosted behind Cloudflare")
        return
    if not coordinator.trusted(os.environ["COORDINATOR_URL"]):
        raise RuntimeError("COORDINATOR_URL must use HTTPS")
    if len(os.getenv("QUEUE_SECRET", "")) < 32:
        raise RuntimeError("Set a random QUEUE_SECRET of at least 32 characters")
    if os.getenv("REPO_TOOLS") == "true" and backend != "sprites":
        raise RuntimeError("Hosted repository tools require the Sprites backend")
    if not os.getenv("INSTALLATION_ID", "").strip():
        raise RuntimeError("Set INSTALLATION_ID to the installations that may use this host, or * for any")
    if not 1 <= int(os.getenv("REVIEW_WORKERS", "1")) <= 16:
        raise RuntimeError("REVIEW_WORKERS must be between 1 and 16")


@asynccontextmanager
async def lifespan(app):
    check_settings()
    app.state.active_jobs = set()
    # Cloudflare holds pending work when hosted. Otherwise SQLite does, with threads to run it.
    with nullcontext() if hosted.enabled() else pool() as threads:
        app.state.threads = threads
        cleanup = asyncio.create_task(sandbox.cleanup()) if Settings.load().backend == "sprites" else None
        try:
            yield
        finally:
            if cleanup:
                cleanup.cancel()
                await asyncio.gather(cleanup, return_exceptions=True)


def create_app():
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(jobs.router if hosted.enabled() else webhook.router)

    @app.get("/healthz")
    async def health():
        return {"ok": True}

    @app.get("/readyz")
    async def ready(request: Request):
        threads = request.app.state.threads
        if threads is not None and not all(t.is_alive() for t in threads):
            return Response(status_code=503)
        return {"ok": True}

    return app
