import asyncio
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager, nullcontext

import httpx
from fastapi import FastAPI, Request, Response

from garmrr.contract import COMMANDS, TRUSTED
from garmrr.jobs.queue import enqueue
from garmrr.jobs.worker import pool
from garmrr.settings import policy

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
    if not os.getenv("WEBHOOK_SECRET"):
        raise RuntimeError("WEBHOOK_SECRET is required")
    policy()  # Fail startup on invalid operator YAML before accepting jobs.
    with pool() if os.getenv("EMBEDDED_WORKER", "true") == "true" else nullcontext() as threads:
        application.state.threads = threads
        yield


app = FastAPI(lifespan=lifespan)


@app.get("/healthz")
async def health():
    return {"ok": True}


@app.get("/readyz")
async def ready(request: Request):
    threads = getattr(request.app.state, "threads", None)
    if not threads or not all(t.is_alive() for t in threads):
        return Response(status_code=503)
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            health = await client.get(os.getenv("AGENT_URL", "http://agent:8000") + "/health")
            if health.status_code == 200 and health.json().get("ok") is True:
                return {"ok": True}
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    return Response(status_code=503)


@app.post("/webhook")
async def receive(request: Request):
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
