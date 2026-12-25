"""Put the model, prompt, tools and addons together and run the agent on Symphony."""

import json
import uuid
from contextlib import aclosing
from time import monotonic

import core_ai
from core_harness import CoreHarness, HarnessConfig, HarnessLimitExceeded

from garmrr.adapters.tracing import SHARED_CHARS, annotate, span
from garmrr.agent.addons.journal import Journal
from garmrr.agent.addons.refusals import Refusals
from garmrr.agent.addons.trace import Trace
from garmrr.agent.addons.watchdog import Watchdog
from garmrr.agent.prompts import ANSWER, REVIEW
from garmrr.agent.tools.bash import Bash
from garmrr.agent.tools.label import Labeler
from garmrr.agent.tools.prove import Prover
from garmrr.agent.tools.report import Reporter
from garmrr.agent.tools.settle import Settler
from garmrr.agent.tools.write_review import Writer
from garmrr.models.comment import rank, summarize
from garmrr.models.diff import review_input
from garmrr.models.text import out_of_quota
from garmrr.settings import Settings, policy


class OutOfQuota(RuntimeError):
    """The model account cannot pay for more calls, so trying again is pointless."""


async def run(model, prompt, data, tools=(), limits=None, stage="review", outcome=None):
    """Run one session and return its record.

    outcome() adds what the tools collected. With it, a session that hits a limit still returns, and stopped names the limit.
    """
    config, settings = policy(), Settings.load()
    model, effort = settings.stage_model(stage, model), config.effort(stage)
    started = monotonic()
    with span("garmrr.session", "agent", stage=stage, model=model, effort=effort or "default") as session:
        text = json.dumps(data, ensure_ascii=False)
        if len(json.dumps(text)) > SHARED_CHARS:  # Otherwise the first turn shows all of it.
            annotate(session, input=data)
        async with aclosing(core_ai.build_default_registry()) as registry:
            harness = CoreHarness(
                registry=registry,
                model_id=model,
                reasoning_effort=effort,
                system_prompt=prompt,
                tools=list(tools),
                addons=[Trace(), Refusals(), Watchdog(config.model_call_seconds), Journal(settings.session_dir)],
                config=HarnessConfig(**(config.limits(stage) if limits is None else limits)),
                session_id=uuid.uuid4().hex,
            )
            try:
                result = await harness.run(text)
            except HarnessLimitExceeded as reached:
                if not outcome:
                    raise
                record = dict(output_text="", tool_calls=[], usage={}, stopped=reached.limit)
            except Exception as error:
                if out_of_quota(str(error)):
                    raise OutOfQuota(str(error)) from error
                raise
            else:
                record = dict(output_text=result.output_text, usage=result.usage.model_dump(),
                              tool_calls=[dict(name=c.name, arguments=c.arguments) for c in result.tool_calls],
                              session_id=harness.session_id, elapsed=round(monotonic() - started, 3))
        if outcome:
            record["outcome"] = outcome()
        stopped = record.get("stopped")
        annotate(session, output={k: record.get(k) for k in ("output_text", "outcome", "stopped")},
                 level="WARNING" if stopped else None, message=stopped)
    return dict(record, model=model)


async def review(model, pr, files, codebase, seconds=None):
    """Review one batch of changed files. codebase is what the agent can read and run, see services/codebase.py.

    seconds is the time left for this pull request. Findings made before it runs out are kept.
    """
    data, anchors = review_input(pr, files)
    budget = policy()
    if budget.request_chars is not None and len(json.dumps(data)) > budget.request_chars:
        raise ValueError("Patch exceeds budget")
    limits = budget.limits("review")
    # The call budget covers exploration only, so a confirmed bug can always be reported.
    calls = limits.pop("max_tool_calls")
    if seconds is not None:
        limits["max_runtime_seconds"] = min(seconds, limits["max_runtime_seconds"] or seconds)
    prover = Prover(codebase.shell) if codebase.shell else None
    reporter = Reporter(anchors, codebase.cite, prover, pr.get("prior", []), pr.get("min_severity"))
    writer = Writer()
    labeler = Labeler(pr.get("available_labels") or ())
    settler = Settler(pr.get("open_findings") or (), codebase.cite)
    bash = Bash(codebase.shell, budget.sandbox.command_seconds, calls, budget.repository_bytes) if codebase.shell else None
    tools = [*codebase.tools, *([bash.tool()] if bash else []), *([prover.tool()] if prover else []),
             reporter.tool(), writer.tool(),
             *([labeler.tool()] if labeler.names else []), *([settler.tool()] if settler.open else [])]
    record = await run(
        model, REVIEW, data, tools, limits, "review", outcome=lambda: dict(
            comments=reporter.comments, rejected=reporter.rejected,
            proofs=len(prover.proofs) if prover else 0, review=writer.text,
            labels=labeler.picked, settled=settler.settled,
        ),
    )
    # Replayed sessions have no live tools, so findings always come from the record.
    outcome = record["outcome"]
    coverage = dict(mode=codebase.mode, tool_calls=len(record.get("tool_calls") or ()), proofs=outcome["proofs"])
    if codebase.warning:
        coverage["warning"] = codebase.warning
    session = dict(model=record["model"], session=record.get("session_id"), elapsed=record.get("elapsed"),
                   usage=record.get("usage", {}))
    stopped = record.get("stopped")
    summary = f"Stopped at {stopped} before finishing." if stopped else record["output_text"]
    return dict(summary=summarize(summary), review=outcome.get("review"), labels=outcome.get("labels") or [],
                stopped=stopped, comments=rank(outcome["comments"]), rejected=outcome["rejected"],
                settled=outcome.get("settled") or [],
                coverage=coverage, session=session)


async def answer(model, question):
    """Answer a reply to one of garmrr's comments."""
    record = await run(model, ANSWER, question, stage="answer")
    text = record["output_text"].strip()
    if not text:
        raise ValueError("Empty answer")
    return text[:1200]
