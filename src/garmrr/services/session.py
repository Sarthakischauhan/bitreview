"""Give a pull request to the agent, in one session within the limits in runs.yaml, and note what it left unread."""

import time
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from garmrr import agent
from garmrr.adapters.tracing import annotate, span
from garmrr.models.usage import input_use
from garmrr.services.codebase import open_codebase
from garmrr.settings import Settings, policy

SO_FAR = "showing what was found so far"


@dataclass
class Result:
    """What the session found."""

    review: str | None = None
    comments: list = field(default_factory=list)
    model: str | None = None
    labels: list = field(default_factory=list)
    settled: list = field(default_factory=list)
    warnings: set = field(default_factory=set)
    reviewed: int = 0
    unread: int = 0


def file_rules(config, files):
    """The rules of a repository that apply to these files."""
    names = [file["filename"] for file in files]
    return config.get("rules", []) + [
        rule
        for scoped in config.get("path_rules", [])
        if any(fnmatchcase(name, scoped["path"]) for name in names)
        for rule in scoped["rules"]
    ]


def select(files, config):
    """Returns the files to review, how many have no patch to show and how many are excluded."""
    wanted = [f for f in files if not any(fnmatchcase(f["filename"], p) for p in config.get("exclude", []))]
    chosen = [{"filename": f["filename"], "patch": f["patch"]} for f in wanted if f.get("patch")]
    return chosen, len(wanted) - len(chosen), len(files) - len(wanted)


async def review_files(pr, files, sandbox=None, seconds=None, model=None, found=None):
    """Open the code and let the agent review these files. The server, the command line and the evals all start here."""
    with span("garmrr.review", review_id=pr.get("review_id", "")) as observation:
        annotate(observation, input={"title": pr.get("title"), "files": [f["filename"] for f in files]})
        async with open_codebase(pr, files, sandbox) as codebase:
            report = await agent.review(model or Settings.load().model, pr, files, codebase, seconds, found)
        session = report.get("session") or {}
        used = [who.get("usage") or {} for who in (session, *(session.get("helpers") or ()))]
        annotate(observation, output=report, metadata=input_use(*used))
        return report


async def review(pr, files, record, sandbox, started, found=None):
    """Run the session in the time that is left and keep its details in the record of this run.

    started is when this pull request began, so setup counts towards its time limit.
    found(finding) is awaited for each finding as soon as it is accepted.
    """
    seconds = policy().worker.review_seconds
    if seconds is not None:
        seconds -= time.monotonic() - started
        if seconds <= 0:
            return Result(review=pr.get("so_far"), warnings={f"Time limit reached, {SO_FAR}"}, unread=len(files))
    report = await review_files(pr, files, sandbox, seconds, found=found)
    record["session"] = {k: report.get(k) for k in ("rejected", "coverage", "session", "stopped", "unread")}
    session, stopped = report.get("session") or {}, report.get("stopped")
    for who in (dict(session, profile="reviewer"), *(session.get("helpers") or ())):
        usage = who.get("usage") or {}
        print("usage", who["profile"], "input", usage.get("prompt_tokens"), "cached", usage.get("cache_read_tokens"),
              "output", usage.get("completion_tokens"), flush=True)
    warnings = {*pr.get("notes", ()), (report.get("coverage") or {}).get("warning"),
                stopped and f"Stopped at {stopped}, {SO_FAR}"}
    unread = len(report.get("unread") or ())
    return Result(
        review=report.get("review") or pr.get("so_far") or (None if stopped else report["summary"]),
        comments=[dict(c, model=session.get("model")) for c in report["comments"]], model=session.get("model"),
        labels=report.get("labels") or [], settled=report.get("settled") or [], warnings=warnings - {None},
        reviewed=len(files) - unread, unread=unread)
