"""Split a pull request into batches and send them to the agent, within the limits in runs.yaml."""

import json
import time
from collections import deque
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from garmrr import agent
from garmrr.adapters.github.content import base_context
from garmrr.adapters.tracing import annotate, span
from garmrr.models.diff import review_input
from garmrr.settings import Settings, policy

SO_FAR = "showing what was found so far"


@dataclass
class Results:
    reports: list
    comments: list = field(default_factory=list)
    summary: str | None = None
    explanation: str | None = None
    labels: list = field(default_factory=list)
    warnings: set = field(default_factory=set)
    reviewed: int = 0
    skipped: int = 0
    stale: bool = False


def batch_rules(config, batch):
    names = [file["filename"] for file in batch]
    return config.get("rules", []) + [
        rule
        for scoped in config.get("path_rules", [])
        if any(fnmatchcase(name, scoped["path"]) for name in names)
        for rule in scoped["rules"]
    ]


def select(files, config):
    config_policy = policy()
    budget = config_policy.worker
    batches = []
    size = 0
    skipped = 0
    excluded = 0
    for file in files:
        if any(fnmatchcase(file["filename"], p) for p in config.get("exclude", [])):
            excluded += 1
            continue
        patch = file.get("patch")
        if not patch or (config_policy.request_chars and len(patch) > config_policy.request_chars):
            skipped += 1
            continue
        if not batches or (budget.patch_chars and size + len(patch) > budget.patch_chars):
            if len(batches) == budget.batches:
                skipped += 1
                continue
            batches.append([])
            size = 0
        batches[-1].append({"filename": file["filename"], "patch": patch})
        size += len(patch)
    return batches, skipped, excluded


async def review(pr, files, sandbox=None, seconds=None):
    with span("garmrr.review", review_id=pr.get("review_id", "")) as observation:
        annotate(observation, input={"title": pr.get("title"), "files": [f["filename"] for f in files]})
        report = await agent.review(Settings.load().model, pr, files, sandbox, seconds)
        annotate(observation, output=report)
        return report


async def review_batches(api, root, path, pr, batches, config, sandbox, started, reports, about=(None, None)):
    """started is when this pull request began, so setup counts towards its time limit.

    reports fills up as batches finish, so a review that fails halfway still leaves a trace.
    about is the summary and explanation readers see now, when this review only covers newer commits.
    """
    results, pending = Results(reports, summary=about[0], explanation=about[1]), deque(batches)
    limits = policy()
    while pending:
        seconds = limits.worker.review_seconds
        if seconds is not None:
            seconds -= time.monotonic() - started
        out_of_time = seconds is not None and seconds <= 0
        if out_of_time or (limits.worker.batches and len(results.reports) >= limits.worker.batches):
            if out_of_time:
                results.warnings.add(f"time limit reached, {SO_FAR}")
            results.skipped += sum(map(len, pending))
            break
        batch = pending.popleft()
        if results.reviewed and api.get(path).raise_for_status().json()["head"]["sha"] != pr["head"]["sha"]:
            results.stale = True
            break
        so_far = dict(summary=results.summary, explanation=results.explanation, labels=results.labels) if results.reviewed or results.summary else None
        pr = dict(pr, so_far=so_far, rules=batch_rules(config, batch), base_context=base_context(api, root, pr["base"]["sha"], batch))
        if limits.request_chars and len(json.dumps(review_input(pr, batch)[0])) > limits.request_chars:
            if len(batch) == 1:
                results.skipped += 1
                results.warnings.add("request size limit exceeded")
            else:
                mid = len(batch) // 2
                pending.extendleft((batch[mid:], batch[:mid]))
            continue
        add(results, batch, await review(pr, batch, sandbox, seconds))
    return results


def add(results, batch, report):
    session = report.get("session") or {}
    usage = session.get("usage") or {}
    print("usage", session.get("model"), "input", usage.get("prompt_tokens"),
          "output", usage.get("completion_tokens"), flush=True)
    results.reviewed += len(batch)
    results.reports.append({k: report.get(k) for k in ("rejected", "coverage", "session", "stopped")})
    # Each batch saw these and updated them for the whole pull request, so the newest replaces the rest.
    if not report.get("stopped"):
        results.summary = report["summary"]
    results.explanation = report.get("explanation") or results.explanation
    results.labels = report.get("labels") or results.labels
    results.comments += [dict(c, model=session.get("model")) for c in report["comments"]]
    if warning := (report.get("coverage") or {}).get("warning"):
        results.warnings.add(warning)
    if report.get("stopped"):
        results.warnings.add(f"stopped at {report['stopped']}, {SO_FAR}")
