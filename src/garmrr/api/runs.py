"""Bridge Symphony HTTP run controls to an agent session."""

import asyncio
import uuid

from core_server import RunContext

from garmrr.adapters.symphony import StageCancelled


async def managed_stage(runs, stage, invoke):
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
