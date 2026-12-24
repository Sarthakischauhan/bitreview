"""Run one agent session on Symphony, using the configured model and budgets."""

import asyncio
import json
import time
import uuid
from contextlib import aclosing
from contextvars import ContextVar

from garmrr.adapters.tracing import annotate, span
from garmrr.models.text import out_of_quota
from garmrr.settings import Settings, policy

# Lets evals record or replay a session instead of running it.
interceptor = ContextVar("interceptor", default=None)


class OutOfQuota(RuntimeError):
    """The model account cannot pay for more calls, so trying again is pointless."""


async def live(model, system, data, tools, limits, *, reasoning_effort=None):
    from core_ai import build_default_registry
    from core_harness import CoreHarness, HarnessConfig, HarnessLimitExceeded, PersistenceAddon

    from garmrr.adapters.session_trace import RefusalLimit, SessionTrace
    from garmrr.adapters.symphony_journal import CheckpointJournal

    directory = Settings.load().session_dir
    started = time.monotonic()
    trace = SessionTrace(model, reasoning_effort)
    async with aclosing(build_default_registry()) as registry:
        agent = CoreHarness(
            registry=registry,
            model_id=model,
            reasoning_effort=reasoning_effort,
            system_prompt=system,
            config=HarnessConfig(**limits),
            tools=list(tools),
            session_id=uuid.uuid4().hex,
            addons=[trace, RefusalLimit(),
                    *([PersistenceAddon(CheckpointJournal(directory))] if directory else [])],
        )
        # Give Symphony time to return its own budget result before enforcing cancellation.
        runtime = limits.get("max_runtime_seconds")
        try:
            result = await asyncio.wait_for(
                agent.run(json.dumps(data, ensure_ascii=False)),
                runtime + 10 if runtime is not None else None,
            )
        except TimeoutError:
            elapsed = time.monotonic() - started
            if runtime is None or elapsed < runtime:
                raise
            raise HarnessLimitExceeded("max_runtime_seconds", elapsed, runtime) from None
        except Exception as exc:
            if out_of_quota(str(exc)):
                raise OutOfQuota(str(exc)) from exc
            raise
        finally:
            trace.close()
    return {
        "output_text": result.output_text,
        "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in result.tool_calls],
        "usage": result.usage.model_dump(),
        "session_id": agent.session_id,
        "elapsed": round(time.monotonic() - started, 3),
    }


async def complete(model, system, data, tools=(), limits=None, stage="review", outcome=None):
    """Run one session and return its record. outcome() adds what its tools collected.

    With outcome, a session that hits a limit still returns what it collected, and stopped names the limit.
    """
    from core_harness import HarnessLimitExceeded

    settings = Settings.load()
    if limits is None:
        limits = policy().limits(stage)
    model = settings.stage_model(stage, model)
    effort = policy().effort(stage)

    async def run():
        with span("garmrr.session", "agent", stage=stage, model=model, effort=effort or "default") as observation:
            annotate(observation, input=data)
            options = {} if effort is None else {"reasoning_effort": effort}
            try:
                record = await live(model, system, data, tools, dict(limits), **options)
            except HarnessLimitExceeded as exc:
                if not outcome:
                    raise
                record = {"output_text": "", "tool_calls": [], "usage": {}, "stopped": exc.limit}
            if outcome:
                record["outcome"] = outcome()
            if observation is not None:
                usage = record.get("usage", {})
                # Each turn reports its own usage to Langfuse. These totals are metadata, so cost is counted once.
                observation.set_attribute("garmrr.input_tokens", usage.get("prompt_tokens", 0))
                observation.set_attribute("garmrr.output_tokens", usage.get("completion_tokens", 0))
                observation.set_attribute("garmrr.tool_calls", len(record.get("tool_calls", [])))
                stopped = record.get("stopped")
                annotate(observation, output={k: record.get(k) for k in ("output_text", "outcome", "stopped")},
                         level="WARNING" if stopped else None, message=stopped)
            return record

    if intercept := interceptor.get():
        request = dict(stage=stage, model=model, effort=effort, system=system, data=data, tools=[t.name for t in tools])
        record = await intercept(request, run)
    else:
        record = await run()
    return dict(record, model=model)
