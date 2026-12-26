"""Run one review of a pull request within its time, and turn the agent's report into what garmrr posts."""

import time
from dataclasses import dataclass, field

from garmrr.agent.models.usage import spent
from garmrr.agent.session import review_files
from garmrr.agent.settings import policy

SO_FAR = "showing what was found so far"


@dataclass
class Result:
    review: str | None = None
    answer: str | None = None
    comments: list = field(default_factory=list)
    model: str | None = None
    labels: list = field(default_factory=list)
    settled: list = field(default_factory=list)
    warnings: set = field(default_factory=set)
    helpers: list = field(default_factory=list)
    spent: dict | None = None
    reviewed: int = 0
    unread: int = 0


async def review(pr, files, record, sandbox, started, found=None):
    seconds = policy().worker.review_seconds
    if seconds is not None:
        seconds -= time.monotonic() - started
        if seconds <= 0:
            return Result(review=pr.get("so_far"), warnings={f"Time limit reached, {SO_FAR}"}, unread=len(files))
    report = await review_files(pr, files, sandbox, seconds, found=found)
    record["session"] = {k: report.get(k) for k in ("rejected", "coverage", "harness", "session", "stopped", "unread")}
    session, stopped = report.get("session") or {}, report.get("stopped")
    sessions = [dict(session, profile="reviewer"), *(session.get("helpers") or ())]
    for who in sessions:
        usage = who.get("usage") or {}
        print("usage", who["profile"], "input", usage.get("prompt_tokens"), "cached", usage.get("cache_read_tokens"),
              "output", usage.get("completion_tokens"), flush=True)
    warnings = {*pr.get("notes", ()), (report.get("coverage") or {}).get("warning"),
                stopped and f"Stopped at {stopped}, {SO_FAR}"}
    unread = len(report.get("unread") or ())
    return Result(
        review=report.get("review") or pr.get("so_far") or (None if stopped else report["summary"]),
        answer=report.get("answer"),
        comments=[dict(c, model=session.get("model")) for c in report["comments"]], model=session.get("model"),
        labels=report.get("labels") or [], settled=report.get("settled") or [], warnings=warnings - {None},
        helpers=[who["profile"] for who in sessions[1:]], spent=spent(sessions), reviewed=len(files) - unread, unread=unread)
