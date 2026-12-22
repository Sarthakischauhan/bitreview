import asyncio
import logging
import os
import threading
from contextlib import contextmanager

from garmrr.services import pull_request
from garmrr.repositories.jobs import LEASE, claim, finish, renew
from garmrr.repositories.database import connect

log = logging.getLogger(__name__)


def heartbeat(job, stop, loop, task):
    with connect() as db:
        while not stop.wait(LEASE / 3):
            try:
                if renew(db, job):
                    continue
            except Exception:
                log.exception("lease renewal failed for job %s", job.id)
            loop.call_soon_threadsafe(task.cancel)
            return


async def execute(db, job):
    stop = threading.Event()
    guard = threading.Thread(
        target=heartbeat, args=(job, stop, asyncio.get_running_loop(), asyncio.current_task()), daemon=True
    )
    guard.start()
    try:
        await pull_request.handle(db, job.payload)
    finally:
        stop.set()
        guard.join()


def consume(stop):
    with connect() as db:
        while not stop.is_set():
            job = claim(db)
            if not job:
                stop.wait(0.5)
                continue
            try:
                asyncio.run(execute(db, job))
            except (Exception, asyncio.CancelledError) as exc:
                db.rollback()
                log.error("job=%s attempt=%s failure=%s", job.id, job.attempts, type(exc).__name__)
                finish(db, job, type(exc).__name__)
            else:
                finish(db, job)


@contextmanager
def pool():
    stop = threading.Event()
    count = int(os.getenv("REVIEW_WORKERS", "2"))
    if not 1 <= count <= 16:
        raise ValueError("REVIEW_WORKERS must be in [1,16]")
    with connect():
        pass
    threads = [threading.Thread(target=consume, args=(stop,), daemon=True) for _ in range(count)]
    for thread in threads:
        thread.start()
    try:
        yield threads
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=5)
