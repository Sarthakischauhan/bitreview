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
    """What the batches found together. reports outlives a review that fails halfway, for its trace."""

    reports: list
    comments: list = field(default_factory=list)
    summary: str | None = None
    explanation: str | None = None
    labels: list = field(default_factory=list)
    fixed: list = field(default_factory=list)
    warnings: set = field(default_factory=set)
    reviewed: int = 0
    skipped: int = 0
    stale: bool = False

    def so_far(self):
        """What readers of the overview see now, for the next batch to extend."""
        if self.reviewed or self.summary:
            return dict(summary=self.summary, explanation=self.explanation, labels=self.labels)
        return None

    def add(self, batch, report):
        session = report.get("session") or {}
        usage = session.get("usage") or {}
        print("usage", session.get("model"), "input", usage.get("prompt_tokens"),
              "output", usage.get("completion_tokens"), flush=True)
        self.reviewed += len(batch)
        self.reports.append({k: report.get(k) for k in ("rejected", "coverage", "session", "stopped")})
        # Each batch saw these and updated them for the whole pull request, so the newest replaces the rest.
        if not report.get("stopped"):
            self.summary = report["summary"]
        self.explanation = report.get("explanation") or self.explanation
        self.labels = report.get("labels") or self.labels
        self.fixed += report.get("fixed") or []
        self.comments += [dict(c, model=session.get("model")) for c in report["comments"]]
        if warning := (report.get("coverage") or {}).get("warning"):
            self.warnings.add(warning)
        if report.get("stopped"):
            self.warnings.add(f"stopped at {report['stopped']}, {SO_FAR}")


def batch_rules(config, batch):
    names = [file["filename"] for file in batch]
    return config.get("rules", []) + [
        rule
        for scoped in config.get("path_rules", [])
        if any(fnmatchcase(name, scoped["path"]) for name in names)
        for rule in scoped["rules"]
    ]


def select(files, config):
    """Group changed files by patch size. Returns the batches, how many files were skipped and how many excluded."""
    limits = policy()
    budget = limits.worker
    batches = []
    size = skipped = excluded = 0
    for file in files:
        if any(fnmatchcase(file["filename"], p) for p in config.get("exclude", [])):
            excluded += 1
            continue
        patch = file.get("patch")
        if not patch or (limits.request_chars and len(patch) > limits.request_chars):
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


async def review_batch(pr, files, sandbox=None, seconds=None):
    with span("garmrr.review", review_id=pr.get("review_id", "")) as observation:
        annotate(observation, input={"title": pr.get("title"), "files": [f["filename"] for f in files]})
        report = await agent.review(Settings.load().model, pr, files, sandbox, seconds)
        annotate(observation, output=report)
        return report


async def review_batches(pull, pr, batches, config, results, sandbox, started):
    """Review one batch after another and collect everything in results.

    started is when this pull request began, so setup counts towards its time limit.
    """
    pending = deque(batches)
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
        if results.reviewed and pull.fetch()["head"]["sha"] != pr["head"]["sha"]:
            results.stale = True
            break
        pr = dict(pr, open_findings=[f for f in pr["open_findings"] if f["id"] not in results.fixed],
                  so_far=results.so_far(), rules=batch_rules(config, batch),
                  base_context=base_context(pull.api, pull.root, pr["base"]["sha"], batch))
        if limits.request_chars and len(json.dumps(review_input(pr, batch)[0])) > limits.request_chars:
            if len(batch) == 1:
                results.skipped += 1
                results.warnings.add("request size limit exceeded")
            else:
                mid = len(batch) // 2
                pending.extendleft((batch[mid:], batch[:mid]))
            continue
        results.add(batch, await review_batch(pr, batch, sandbox, seconds))
