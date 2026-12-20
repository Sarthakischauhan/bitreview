import asyncio
import hashlib
import hmac
import json
import os
import queue
import sqlite3
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response

from bitreview.contract import TRUSTED
from bitreview.github import pipeline

ACTIONS = {"opened", "reopened", "synchronize", "ready_for_review"}
jobs = queue.Queue()
queued = set()
lock = threading.Lock()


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
        and (comment.get("body") or "").strip().startswith("/bitreview")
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


def enqueue(job):
    with lock:
        if job in queued:
            return
        queued.add(job)
    jobs.put(job)


def consume():
    db = sqlite3.connect(os.getenv("STATE_DB", "reviews.sqlite3"))
    db.execute("create table if not exists done (id text primary key)")
    while True:
        job = jobs.get()
        with lock:
            queued.discard(job)
        try:
            asyncio.run(pipeline.handle(db, job))
        except Exception as error:
            print(job[1], job[2], job[3], type(error).__name__, flush=True)


@asynccontextmanager
async def lifespan(_):
    if not os.getenv("WEBHOOK_SECRET"):
        raise RuntimeError("WEBHOOK_SECRET is required")
    threading.Thread(target=consume, daemon=True).start()
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/healthz")
async def health():
    return {"ok": True}


@app.post("/webhook")
async def receive(request: Request):
    if int(request.headers.get("content-length") or 0) > 26_000_000:
        return Response(status_code=413)
    body = await request.body()
    secret = os.environ["WEBHOOK_SECRET"]
    if not signed(secret, body, request.headers.get("X-Hub-Signature-256")):
        return Response(status_code=401)
    job = route(request.headers.get("X-GitHub-Event"), json.loads(body))
    if job:
        enqueue(job)
        print(job[1], job[2], job[3], "queued", flush=True)
    return Response(status_code=202)
