"""Run one agent session on Symphony, live or from a recorded cassette."""

import asyncio
import hashlib
import json
import os
import time
import uuid
from contextlib import aclosing
from contextvars import ContextVar
from functools import partial
from pathlib import Path

from garmrr.adapters.tracing import span
from garmrr.settings import Settings, policy

trace = ContextVar("trace", default=None)
stage_runner = ContextVar("stage_runner", default=None)


class StageCancelled(Exception):
    """An operator stopped this session."""


def key(model, system, data, tools):
    names = sorted(t.name for t in tools)
    text = json.dumps([model, system, data, names], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


async def live(model, system, data, tools, limits, *, reasoning_effort=None, session_id=None, run_id=None, sink=None):
    from core_ai import build_default_registry
    from core_harness import CoreHarness, HarnessConfig, PersistenceAddon

    from garmrr.adapters.journal import CheckpointJournal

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
    """Run one session. outcome() captures what its tools collected, so cassettes can replay it."""
    settings = Settings.load()
    if limits is None:
        limits = policy().limits(stage)
    model = settings.stage_model(stage, model)
    mode = os.getenv("CASSETTE_MODE", "live")
    folder = os.getenv("CASSETTE_DIR")
    effort = policy().effort(stage)
    identity = [model, effort] if effort else model
    path = Path(folder) / f"{stage}-{key(identity, system, data, tools)}.json" if folder else None
    if mode == "replay":
        record = json.loads(path.read_text())
    else:
        with span("garmrr." + stage, **{"gen_ai.request.model": model}) as observation:
            invoke = partial(live, model, system, data, tools, dict(limits or {}))
            if effort is not None:
                invoke = partial(invoke, reasoning_effort=effort)
            runner = stage_runner.get()
            record = await (runner(stage, invoke) if runner else invoke())
            if outcome:
                record["outcome"] = outcome()
            if observation is not None:
                usage = record.get("usage", {})
                observation.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
                observation.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
                observation.set_attribute("garmrr.tool_calls", len(record.get("tool_calls", [])))
        if mode == "record" and path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
    if (log := trace.get()) is not None:
        log.append(dict(record, stage=stage, model=model, reasoning_effort=effort))
    return record
