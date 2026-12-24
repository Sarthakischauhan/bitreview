"""Run one queued job under its pull request's lease. Cloudflare owns pending work, this process only live tasks."""

import asyncio
import logging
import os
from contextlib import suppress
from functools import partial

import httpx

from garmrr.adapters.coordinator import Lease, active
from garmrr.adapters.symphony import OutOfQuota
from garmrr.models.text import reason
from garmrr.repositories.database import connect
from garmrr.services import failures

log = logging.getLogger(__name__)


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
    except (Exception, asyncio.CancelledError) as exc:
        log.warning("Review interrupted for %s by %s", lease.fields["delivery"], reason(exc))
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        if isinstance(exc, OutOfQuota):
            lease.reason = "quota"
        try:
            await lease.send("release")
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("Lease release failed, waiting for expiry")
    finally:
        active.reset(token)
        for task in (run, beat):
            task.cancel()
        await asyncio.gather(run, beat, return_exceptions=True)


async def in_thread(job, lease, handle):
    """Keep slow work off the server's loop. Cancelling this cancels the review and waits until it has cleaned up."""
    cancel, stopping = None, False

    async def main():
        nonlocal cancel
        cancel = partial(asyncio.get_running_loop().call_soon_threadsafe, asyncio.current_task().cancel)
        if stopping:  # Cancelled before this thread got going.
            asyncio.current_task().cancel()
        await execute(job, lease, handle)

    thread = asyncio.ensure_future(asyncio.to_thread(lambda: asyncio.run(main())))
    try:
        await asyncio.shield(thread)
    except asyncio.CancelledError:
        stopping = True
        if cancel:
            with suppress(RuntimeError):  # It finished just now.
                cancel()
        await asyncio.gather(thread, return_exceptions=True)
        raise


async def stop(tasks):
    """End running reviews when the server stops. Their leases are released, so the queue delivers them again."""
    running = [task for task in tasks if isinstance(task, asyncio.Task)]
    for task in running:
        task.cancel()
    await asyncio.gather(*running, return_exceptions=True)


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
            task = asyncio.create_task(in_thread(job, lease, handle))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            return "pending"
        if state == "failed":
            try:
                await asyncio.to_thread(failures.report, job, message["delivery"], sha, lease.reason)
                return "done"
            except Exception as exc:  # The queue asks again in a minute.
                log.warning("Failure of %s not reported: %s", message["delivery"], reason(exc))
        return state
    finally:
        tasks.discard(lease)
