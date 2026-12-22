"""Cloudflare owns pending work. Render holds only live tasks and review history."""

import asyncio
import logging
import os

import httpx

from garmrr.adapters.coordinator import Lease, active
from garmrr.repositories.database import connect

log = logging.getLogger(__name__)


def enabled():
    """Setting COORDINATOR_URL means a Cloudflare Worker and Durable Object sit in front."""
    return bool(os.getenv("COORDINATOR_URL"))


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
        if run in done:
            await run
        else:
            await beat
            # A newer GitHub head superseded this delivery. Cancel the old
            # agent and unwind its sandbox before releasing ownership.
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        await lease.confirm("finish")
    except Exception as exc:
        log.warning("Hosted review interrupted for %s by %s", lease.fields["delivery"], type(exc).__name__)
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
