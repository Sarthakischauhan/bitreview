"""Run one agent session on Symphony, using the configured model and budgets."""

import asyncio
import json
import time
import uuid
from contextlib import aclosing
from contextvars import ContextVar

import core_ai
import core_harness
from core_ai import StreamEvent
from core_harness import Addon, HarnessLimitExceeded, PersistenceAddon

from garmrr.adapters.symphony_journal import CheckpointJournal
from garmrr.adapters.symphony_trace import SessionTrace
from garmrr.adapters.tracing import SHARED_CHARS, annotate, span
from garmrr.models.text import out_of_quota
from garmrr.settings import Settings, policy

# Lets evals record or replay a session instead of running it.
interceptor = ContextVar("interceptor", default=None)


class OutOfQuota(RuntimeError):
    """The model account cannot pay for more calls, so trying again is pointless."""


class RefusalLimit(Addon):
    """End a session that keeps making calls garmrr refuses. Accepted findings are kept."""

    name = "refusals"
    MAX = 5

    def __init__(self):
        self.count = 0

    async def on_tool(self, *, tool_call, result):
        refused = str(result.content).startswith("refused:")
        self.count = self.count + 1 if refused else 0
        if self.count >= self.MAX:
            raise HarnessLimitExceeded("refused_calls", self.count, self.MAX, "Too many refused calls in a row")


RETRIES = 2  # Of a call that took too long, as in the OpenAI and Anthropic SDKs.


def watched(stream, seconds):
    """Give each model call a time limit, then start it again.

    Symphony gives up only when a connection is silent, so a call that never ends but keeps sending
    something would hold the whole review.
    """
    async def events(*args, **options):
        now = asyncio.get_running_loop().time
        for attempt in range(1, RETRIES + 2):
            deadline, started = now() + seconds, False
            async with aclosing(stream(*args, **options)) as source:
                try:
                    while True:
                        # Around each step, not the loop, so that it never cancels the caller.
                        async with asyncio.timeout_at(deadline):
                            event = await anext(source)
                        if event.type == "retry":  # Symphony starts the call again itself, perhaps after a rate limit.
                            deadline = now() + (event.retry_after or 0) + seconds
                        else:
                            started = True
                        given = now()
                        yield event
                        deadline += now() - given  # The caller's own time does not count.
                except StopAsyncIteration:
                    return
                except TimeoutError:
                    pass
            if attempt <= RETRIES:
                yield StreamEvent(type="retry", retry_attempt=attempt, retry_reason=f"no complete answer in {seconds:g}s",
                                  retry_resets_stream=started)
        raise HarnessLimitExceeded("model_call_seconds", seconds, seconds)

    return events


async def live(model, system, data, tools, limits, *, reasoning_effort=None):
    directory = Settings.load().session_dir
    started = time.monotonic()
    trace = SessionTrace(model, reasoning_effort)
    async with aclosing(core_ai.build_default_registry()) as registry:
        if seconds := policy().model_call_seconds:
            registry.stream = watched(registry.stream, seconds)
        agent = core_harness.CoreHarness(
            registry=registry,
            model_id=model,
            reasoning_effort=reasoning_effort,
            system_prompt=system,
            config=core_harness.HarnessConfig(**limits),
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
    settings = Settings.load()
    if limits is None:
        limits = policy().limits(stage)
    model = settings.stage_model(stage, model)
    effort = policy().effort(stage)

    async def run():
        with span("garmrr.session", "agent", stage=stage, model=model, effort=effort or "default") as observation:
            if len(json.dumps(json.dumps(data))) > SHARED_CHARS:  # Otherwise the first turn shows all of it.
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
