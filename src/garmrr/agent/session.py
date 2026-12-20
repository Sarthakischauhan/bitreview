import asyncio
import hashlib
import json
import os
import time
from contextlib import aclosing
from contextvars import ContextVar
from pathlib import Path

trace = ContextVar("trace", default=None)


def key(model, system, data, tools):
    names = sorted(t.name for t in tools)
    text = json.dumps([model, system, data, names], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


async def live(model, system, data, tools, limits):
    from core_ai import build_default_registry
    from core_harness import CoreHarness, HarnessConfig

    started = time.monotonic()
    async with aclosing(build_default_registry()) as registry:
        agent = CoreHarness(
            registry=registry,
            model_id=model,
            system_prompt=system,
            config=HarnessConfig(**limits),
            tools=list(tools),
        )
        result = await asyncio.wait_for(
            agent.run(json.dumps(data, ensure_ascii=False)),
            limits.get("max_runtime_seconds", 120) + 10,
        )
    return {
        "output_text": result.output_text,
        "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in result.tool_calls],
        "usage": result.usage.model_dump(),
        "elapsed": round(time.monotonic() - started, 3),
    }


async def complete(model, system, data, tools=(), limits=None, stage="ask"):
    """Run one harness session; CASSETTE_MODE=record|replay stores or reuses results."""
    mode = os.getenv("CASSETTE_MODE", "live")
    folder = os.getenv("CASSETTE_DIR")
    path = Path(folder) / f"{stage}-{key(model, system, data, tools)}.json" if folder else None
    if mode == "replay":
        record = json.loads(path.read_text())
    else:
        record = await live(model, system, data, tools, dict(limits or {}))
        if mode == "record" and path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
    if (log := trace.get()) is not None:
        log.append(dict(record, stage=stage))
    return record
