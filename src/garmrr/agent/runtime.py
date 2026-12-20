"""Submit stage-specific harnesses to the HTTP service's Symphony run manager."""

import asyncio
import uuid
from contextvars import ContextVar

from core_server import RunContext, RunManager

manager: ContextVar[RunManager | None] = ContextVar("review_manager", default=None)


class StageCancelled(Exception):
    """An operator stopped this stage. Do not start a fallback review."""


async def execute(stage, invoke):
    runs = manager.get()
    if runs is None:
        # Offline CLI and evaluation calls have no server lifecycle.
        return await invoke()

    session_id = uuid.uuid4().hex
    result = None

    async def run(run_id, sink):
        nonlocal result
        result = await invoke(session_id=session_id, run_id=run_id, sink=sink)

    record = await runs.start(RunContext(session_id=session_id), run)
    print(f"stage={stage} run_id={record.run_id}", flush=True)
    try:
        await asyncio.shield(record.task)
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            await runs.cancel(record.run_id)
            raise
        raise StageCancelled(stage) from None
    if record.status != "completed" or result is None:
        raise RuntimeError(f"Symphony stage {stage} failed")
    return dict(result, run_id=record.run_id, session_id=session_id)
