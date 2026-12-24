"""Review one batch of changed files with a single agent loop."""

import json

from garmrr.adapters import symphony
from garmrr.agent.codebase import open_codebase
from garmrr.agent.prompts import REVIEW
from garmrr.agent.tools.explain import Explainer
from garmrr.agent.tools.label import Labeler
from garmrr.agent.tools.prove import Prover
from garmrr.agent.tools.report import Reporter
from garmrr.agent.tools.settle import Settler
from garmrr.models.comment import rank, summarize
from garmrr.models.diff import review_input
from garmrr.settings import policy


async def review(model, pr, files, sandbox=None, seconds=None):
    """seconds is the time left for this pull request. Findings made before it runs out are kept."""
    data, anchors = review_input(pr, files)
    budget = policy()
    if budget.request_chars is not None and len(json.dumps(data)) > budget.request_chars:
        raise ValueError("Patch exceeds budget")
    limits = budget.limits("review")
    # The call budget covers exploration only, so a confirmed bug can always be reported.
    calls = limits.pop("max_tool_calls")
    if seconds is not None:
        limits["max_runtime_seconds"] = min(seconds, limits["max_runtime_seconds"] or seconds)
    async with open_codebase(pr, data["patches"], calls, sandbox) as codebase:
        prover = Prover(codebase.shell) if codebase.shell else None
        reporter = Reporter(anchors, codebase.cite, prover, pr.get("prior", []), pr.get("min_severity"))
        explainer = Explainer({f["filename"] for f in files}, (pr.get("so_far") or {}).get("explanation") or "")
        labeler = Labeler(pr.get("available_labels") or ())
        settler = Settler(pr.get("open_findings") or (), codebase.cite)
        tools = [*codebase.tools, *([prover.tool()] if prover else []), reporter.tool(), explainer.tool(),
                 *([labeler.tool()] if labeler.names else []), *([settler.tool()] if settler.open else [])]
        record = await symphony.complete(
            model, REVIEW, data, tools, limits, "review", outcome=lambda: dict(
                comments=reporter.comments, rejected=reporter.rejected,
                files_read=len(codebase.reads), proofs=len(prover.proofs) if prover else 0, explanation=explainer.text,
                labels=labeler.picked, fixed=settler.fixed,
            ),
        )
        warning = codebase.warning
    # Replayed sessions have no live tools, so findings always come from the record.
    outcome = record["outcome"]
    coverage = dict(mode=codebase.mode, tool_calls=len(record.get("tool_calls") or ()),
                    files_read=outcome["files_read"], proofs=outcome["proofs"])
    if warning:
        coverage["warning"] = warning
    session = dict(model=record["model"], session=record.get("session_id"), elapsed=record.get("elapsed"),
                   usage=record.get("usage", {}))
    stopped = record.get("stopped")
    summary = f"Stopped at {stopped} before finishing." if stopped else record["output_text"]
    return dict(summary=summarize(summary), explanation=outcome.get("explanation"), labels=outcome.get("labels") or [],
                stopped=stopped, comments=rank(outcome["comments"]), rejected=outcome["rejected"],
                fixed=outcome.get("fixed") or [],
                coverage=coverage, session=session)
