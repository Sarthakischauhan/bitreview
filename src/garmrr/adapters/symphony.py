"""Run one agent session on Symphony, and let a host observe or replace it."""

import asyncio
import json
import time
import uuid
from contextlib import aclosing
from contextvars import ContextVar
from functools import partial

from garmrr.adapters.tracing import span
from garmrr.settings import Settings, policy

# Hooks for hosts. trace collects records, stage_runner tracks live runs, interceptor may skip them.
trace = ContextVar("trace", default=None)
stage_runner = ContextVar("stage_runner", default=None)
interceptor = ContextVar("interceptor", default=None)


class StageCancelled(Exception):
    """An operator stopped this session."""


async def live(model, system, data, tools, limits, *, reasoning_effort=None, session_id=None, run_id=None, sink=None):
    from core_ai import build_default_registry
    from core_harness import CoreHarness, HarnessConfig, PersistenceAddon

    from garmrr.adapters.symphony_journal import CheckpointJournal

    directory = Settings.load().session_dir
    started = time.monotonic()
    async with aclosing(build_default_registry()) as registry:
        agent = CoreHarness(
            registry=registry,
            model_id=model,
            reasoning_effort=reasoning_effort,
            system_prompt=system,
            config=HarnessConfig(**limits),
            tools=list(tools),
            session_id=session_id or uuid.uuid4().hex,
            agent_id=run_id,
            sink=sink,
            addons=[PersistenceAddon(CheckpointJournal(directory))] if directory else [],
        )
        # Give Symphony time to return its own budget result before enforcing cancellation.
        runtime = limits.get("max_runtime_seconds")
        result = await asyncio.wait_for(
            agent.run(json.dumps(data, ensure_ascii=False)),
            runtime + 10 if runtime is not None else None,
        )
    return {
        "output_text": result.output_text,
        "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in result.tool_calls],
        "usage": result.usage.model_dump(),
        "session_id": agent.session_id,
        "elapsed": round(time.monotonic() - started, 3),
    }


async def complete(model, system, data, tools=(), limits=None, stage="review", outcome=None):
    """Run one session and return its record. outcome() adds what its tools collected."""
    settings = Settings.load()
    if limits is None:
        limits = policy().limits(stage)
    model = settings.stage_model(stage, model)
    effort = policy().effort(stage)

    async def run():
        with span("garmrr." + stage, **{"gen_ai.request.model": model}) as observation:
            options = {} if effort is None else {"reasoning_effort": effort}
            invoke = partial(live, model, system, data, tools, dict(limits), **options)
            runner = stage_runner.get()
            record = await (runner(stage, invoke) if runner else invoke())
            if outcome:
                record["outcome"] = outcome()
            if observation is not None:
                usage = record.get("usage", {})
                observation.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
                observation.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
                observation.set_attribute("garmrr.tool_calls", len(record.get("tool_calls", [])))
            return record

    if intercept := interceptor.get():
        request = dict(stage=stage, model=model, effort=effort, system=system, data=data, tools=[t.name for t in tools])
        record = await intercept(request, run)
    else:
        record = await run()
    if (log := trace.get()) is not None:
        log.append(dict(record, stage=stage, model=model, reasoning_effort=effort))
    return record
