import asyncio
import hashlib
import hmac
import json
import os
import re
import time
from contextlib import asynccontextmanager, nullcontext

import httpx
from fastapi import FastAPI, Request, Response

from garmrr.adapters.agent_client import connect_agent, mount
from garmrr.adapters.github.auth import allowed
from garmrr.repositories.jobs import enqueue, track_delivery
from garmrr.services import hosted
from garmrr.services.commands import COMMANDS, TRUSTED
from garmrr.services.worker import pool
from garmrr.settings import Settings, embedded, policy

ACTIONS = {"opened", "reopened", "synchronize", "ready_for_review"}


def signed(secret, body, signature):
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + digest, signature or "")


def route(event, payload):
    installation = (payload.get("installation") or {}).get("id")
    repo = (payload.get("repository") or {}).get("full_name")
    action = payload.get("action")
    comment = payload.get("comment") or {}
    human = (comment.get("user") or {}).get("type") != "Bot"
    if not installation or not repo:
        return None
    if event == "pull_request" and action in ACTIONS:
        return installation, repo, payload["pull_request"]["number"], "review"
    if (
        event == "issue_comment"
        and action == "created"
        and human
        and "pull_request" in (payload.get("issue") or {})
        and comment.get("author_association") in TRUSTED
        and (comment.get("body") or "").strip().startswith(COMMANDS)
    ):
        return installation, repo, payload["issue"]["number"], "review"
    if (
        event == "pull_request_review_comment"
        and action == "created"
        and human
        and comment.get("in_reply_to_id")
    ):
        return installation, repo, payload["pull_request"]["number"], "chat"
    return None


@asynccontextmanager
async def lifespan(application):
    if os.getenv("GARMRR_QUEUE_ONLY") == "true":
        if len(os.getenv("QUEUE_SECRET", "")) < 32:
            raise RuntimeError("Set a random QUEUE_SECRET of at least 32 characters")
    elif not os.getenv("WEBHOOK_SECRET"):
        raise RuntimeError("WEBHOOK_SECRET is required")
    if embedded():
        from garmrr.api.agent import app as agent

        mount(agent)
        key = {"sprites": "SPRITES_TOKEN", "e2b": "E2B_API_KEY"}.get(Settings.load().backend)
        if key and not os.getenv(key):
            raise RuntimeError(f"{key} required for sandbox verification")
    policy()  # Fail startup on invalid operator YAML before accepting jobs.
    if hosted.enabled():
        if not embedded() or os.getenv("GARMRR_QUEUE_ONLY") != "true" or not os.getenv("COORDINATOR_URL", "").startswith("https://"):
            raise RuntimeError("Coordinated mode requires embedded queue ingress and an HTTPS coordinator")
        if os.getenv("REPO_TOOLS") == "true" and Settings.load().backend != "sprites":
            raise RuntimeError("Hosted repository tools require the Sprites backend")
        if not os.getenv("INSTALLATION_ID", "").strip():
            raise RuntimeError("Set INSTALLATION_ID to the installations that may use this host, or * for any")
        if not 1 <= int(os.getenv("REVIEW_WORKERS", "1")) <= 16:
            raise RuntimeError("Invalid review concurrency")
    application.state.active_jobs = set()
    local_pool = not hosted.enabled() and os.getenv("EMBEDDED_WORKER", "true") == "true"
    with pool() if local_pool else nullcontext() as threads:
        application.state.threads = threads
        cleanup = None
        if embedded() and Settings.load().backend == "sprites":
            from garmrr.adapters.sandbox.expiry import watch

            cleanup = asyncio.create_task(watch())
        try:
            yield
        finally:
            if cleanup:
                cleanup.cancel()
                await asyncio.gather(cleanup, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/healthz")
async def health():
    return {"ok": True}


@app.get("/readyz")
async def ready(request: Request):
    threads = getattr(request.app.state, "threads", None)
    if not hosted.enabled() and os.getenv("EMBEDDED_WORKER", "true") == "true" and (not threads or not all(t.is_alive() for t in threads)):
        return Response(status_code=503)
    try:
        async with connect_agent() as client:
            health = await client.get("/health", timeout=2)
            if health.status_code == 200 and health.json().get("ok") is True:
                return {"ok": True}
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    return Response(status_code=503)


@app.post("/webhook")
async def receive(request: Request):
    if os.getenv("GARMRR_QUEUE_ONLY") == "true":
        return Response(status_code=404)
    if int(request.headers.get("content-length") or 0) > 26_000_000:
        return Response(status_code=413)
    body = await request.body()
    secret = os.environ["WEBHOOK_SECRET"]
    if not signed(secret, body, request.headers.get("X-Hub-Signature-256")):
        return Response(status_code=401)
    try:
        job = route(request.headers.get("X-GitHub-Event"), json.loads(body))
    except (KeyError, ValueError, TypeError, AttributeError):
        return Response(status_code=400)
    if job:
        await asyncio.to_thread(enqueue, job, delivery=request.headers.get("X-GitHub-Delivery"))
        print(job[1], job[2], job[3], "queued", flush=True)
    return Response(status_code=202)


@app.post("/jobs")
async def delivery_status(request: Request):
    if os.getenv("GARMRR_QUEUE_ONLY") != "true":
        return Response(status_code=404)
    signature = request.headers.get("X-Garmrr-Signature", "")
    if not re.fullmatch(r"sha256=[0-9a-f]{64}", signature):
        return Response(status_code=401)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 8192:
            return Response(status_code=413)
        body.extend(chunk)
    if not signed(os.environ["QUEUE_SECRET"], body, signature):
        return Response(status_code=401)
    try:
        message = json.loads(body)
        delivery = message["delivery"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", delivery):
            return Response(status_code=400)
        if abs(time.time() - message["timestamp"]) > 300:
            return Response(status_code=401)
        job = route(message["event"], message["payload"])
    except (TypeError, KeyError, ValueError, AttributeError):
        return Response(status_code=400)
    if job and not allowed(job[0]):
        job = None
    if job and hosted.enabled():
        from garmrr.services.pull_request import handle

        state = await hosted.dispatch(request.app.state.active_jobs, job, message, handle)
    else:
        state = await asyncio.to_thread(track_delivery, job, delivery) if job else "done"
    if state == "done":
        return Response(status_code=200, headers={"X-Garmrr-Done": delivery})
    if state == "failed":
        return Response(status_code=503)
    return Response(status_code=202, headers={"X-Garmrr-Pending": delivery})
