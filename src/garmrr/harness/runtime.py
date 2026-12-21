"""Optional stage runner supplied by a host. CLI and eval invoke stages directly."""

from contextvars import ContextVar

stage_runner = ContextVar("stage_runner", default=None)


class StageCancelled(Exception):
    """An operator stopped this stage. Do not start a fallback review."""


async def execute(stage, invoke):
    runner = stage_runner.get()
    if runner is None:
        return await invoke()
    return await runner(stage, invoke)
