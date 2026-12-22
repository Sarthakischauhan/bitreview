"""Cloudflare owns pending work. Render holds only live tasks and review history."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from contextvars import ContextVar
from urllib.parse import urlsplit

import httpx

from garmrr.storage.database import connect

log = logging.getLogger(__name__)
active = ContextVar("review_lease", default=None)
# The coordinator grants 90 seconds. Stop retrying early enough that no other run can own the PR.
LEASE = 90
MARGIN = 15
RETRY = 3


def transient(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return isinstance(exc, httpx.TransportError)


def enabled():
    return os.getenv("GARMRR_COORDINATED") == "true"


class Lease:
    def __init__(self, job, delivery, sha):
        installation, repo, number, _ = job
        self.sha = sha
        self.current = None
        self.until = 0
        self.fields = dict(scope=f"{installation}:{repo.lower()}:{number}",
                           delivery=delivery, owner=uuid.uuid4().hex)

    async def send(self, action):
        started = time.monotonic()
        url = os.environ["COORDINATOR_URL"].rstrip("/")
        if urlsplit(url).scheme != "https":
            raise ValueError("HTTPS coordinator required")
        data = json.dumps(dict(self.fields, timestamp=int(time.time()), action=action)).encode()
        sig = hmac.new(os.environ["QUEUE_SECRET"].encode(), b"lease:" + data, hashlib.sha256)
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            response = await client.post(url + "/lease", content=data, headers={"X-Garmrr-Lease": sig.hexdigest()})
        result = response.raise_for_status().json()
        if result["state"] == "claimed":
            self.fields["generation"] = result["generation"]
        if result["state"] in ("claimed", "renewed"):
            self.until = started + LEASE - MARGIN
        return result["state"]

    async def confirm(self, action):
        """Ride out coordinator blips while the last confirmed lease still protects this run."""
        while True:
            try:
                return await self.send(action)
            except httpx.HTTPError as exc:
                if not transient(exc) or time.monotonic() + RETRY >= self.until:
                    raise
                log.warning("Lease %s retrying after %s", action, type(exc).__name__)
            await asyncio.sleep(RETRY)

    async def check(self):
        if await self.confirm("renew") != "renewed":
            raise RuntimeError("Review lease lost")


async def guard():
    if lease := active.get():
        await lease.check()


async def execute(job, lease, handle):

    async def heartbeat():
        while True:
            await asyncio.sleep(20)
            await lease.check()
            try:
                if lease.current and not await asyncio.to_thread(lease.current):
                    return
            except httpx.HTTPError as exc:
                # Advisory only. The pipeline checks the head again before it publishes.
                log.warning("Head check skipped after %s", type(exc).__name__)

    async def review():
        with connect() as db:
            await handle(db, job)

    token = active.set(lease)
    beat = asyncio.create_task(heartbeat())
    run = asyncio.create_task(review())
    try:
        done, _ = await asyncio.wait([run, beat], return_when=asyncio.FIRST_COMPLETED)
        if run not in done:
            await beat
            # A newer GitHub head superseded this delivery. Cancel the old
            # harness and unwind its sandbox before releasing ownership.
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
            await lease.confirm("finish")
            return
        await run
        await lease.confirm("finish")
    except Exception:
        log.warning("Hosted review interrupted for %s", lease.fields["delivery"])
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        try:
            await lease.send("release")
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("Lease release failed, waiting for expiry")
    finally:
        active.reset(token)
        for task in (run, beat):
            task.cancel()
        await asyncio.gather(run, beat, return_exceptions=True)


async def dispatch(tasks, job, message, handle):
    sha = None
    if message["event"] == "pull_request":
        sha = (message["payload"]["pull_request"].get("head") or {}).get("sha")
    lease = Lease(job, message["delivery"], sha)
    if len(tasks) >= int(os.getenv("REVIEW_WORKERS", "1")):
        return "pending"
    # Reserve capacity before awaiting the claim so concurrent HTTP requests
    # cannot both take the final slot.
    tasks.add(lease)
    try:
        state = await lease.send("claim")
        if state == "claimed":
            task = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(execute(job, lease, handle))))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            return "pending"
        return state
    finally:
        tasks.discard(lease)
