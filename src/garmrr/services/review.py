"""Review one commit of a pull request: choose what to send, run the agent, decide the verdict, post it."""

import json
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import Any

from garmrr.adapters import coordinator
from garmrr.adapters.github.auth import GitHubError
from garmrr.adapters.github.content import guidance
from garmrr.adapters.github.pull_request import PullRequest
from garmrr.adapters.github.snapshot import prepare
from garmrr.agent.tools.finish import MOST_LABELS
from garmrr.models import presentation, verdict
from garmrr.models.comment import rank
from garmrr.models.config import GUIDANCE
from garmrr.models.diff import UNOPENED, shown_fix
from garmrr.repositories.reviews import Reviews
from garmrr.services import profiles, session
from garmrr.services.feedback import learn, still_open
from garmrr.services.live import Live, key, unseen
from garmrr.services.sandbox import Sandbox
from garmrr.settings import Settings


@dataclass(frozen=True)
class Target:
    """One pull request at one commit, and the command that asked for this review, or 0."""

    pull: PullRequest
    store: Reviews
    pr: dict[str, Any]
    publish: bool
    token: Callable
    request: int
    reviews: list  # garmrr's own earlier reviews
    overview: dict | None  # the comment that is kept up to date
    focus: str = ""  # what the command asked to look at

    @property
    def sha(self):
        return self.pr["head"]["sha"]

    @property
    def base(self):
        return self.pr["base"]["sha"]

    @property
    def scope(self):
        """Dry runs and live runs keep separate histories."""
        return f"{self.publish}:{self.pull.path}"

    @property
    def key(self):
        return f"{self.scope}:{self.sha}:{self.request}"

    @property
    def run_id(self):
        return f"manual:{self.scope}:{self.request}"

    @property
    def marker(self):
        return f"<!-- garmrr:{self.sha}:{self.request} -->"

    @property
    def shown(self):
        """The overview as readers see it now."""
        return (self.overview or {}).get("body") or ""


async def run(target, config, record, since, full):
    started = time.monotonic()
    pull, sha, publish = target.pull, target.sha, target.publish
    files = pull.files(target.base, sha)
    scope, since = incremental(target, files, since, full)
    chosen, skipped, excluded = session.select(scope, config)
    if publish and chosen:
        target = replace(target, overview=await announce(target))
    pr = agent_input(target, config, record["id"], chosen, since)
    live = Live(target) if publish else None
    machine, whole_code = open_source(target, pr, chosen)
    async with machine as sandbox:
        results = (await session.review(pr, chosen, record, sandbox, started, live and live.post) if chosen
                   else session.Result(review=pr["so_far"]))
    comments = rank(results.comments)
    if publish and comments:
        new = unseen(pull, comments)
        comments = [c for c in comments if key(c) in live.posted or c in new]
    current = pull.fetch()
    if current["head"]["sha"] != sha or current["state"] != "open" or current["draft"]:
        record["status"] = "stale"
        return

    skipped += results.unread + max(0, current.get("changed_files", len(files)) - len(files))
    incomplete = bool(skipped or results.warnings)
    earlier = verdict.completed([r.get("body") or "" for r in target.reviews] + [target.shown])
    patchy = bool(since and since not in earlier)
    complete = bool(results.reviewed and whole_code and not (incomplete or excluded or patchy))
    verdicts = {s["id"]: s for s in results.settled}
    settled = [explained(pull, sha, dict(f, **verdicts[f["id"]])) for f in pr["open_findings"] if f["id"] in verdicts]
    gone = {f["comment"] for f in settled} | set(live.posted.values() if live else ())
    before = still_open(pull, pr)  # Without the ones posted just now, because comments has them.
    if before is not None:
        before = [f for f in before if f["comment"] not in gone]
    decision = verdict.decide(severities(before, comments), complete)
    event = verdict.event(decision, config, pr)
    offered = {label["name"] for label in pr.get("available_labels") or ()}
    labels = [] if incomplete else [name for name in results.labels if name in offered][:MOST_LABELS]
    record.update(eligible=len(comments), status="skipped" if publish else "dry_run", comments=comments,
                  verdict=decision, event=event, labels=labels)

    notes = presentation.notes(
        sha, since, results.reviewed, warnings=sorted(results.warnings), skipped=skipped, excluded=excluded,
        images=sum(f["patch"].startswith(UNOPENED) for f in chosen),
        patches_only=chosen and not whole_code, patchy=patchy, known=before is not None)
    body = presentation.overview(
        target.marker + verdict.COMPLETE * complete, decision, rank(comments + (before or [])),
        results.review, notes, results.model, results.reviewed, before is not None, Settings.load().edge,
        settled and presentation.closed(settled, pr["html_url"]))
    if not publish:
        show(comments, body, dict(verdict=decision, event=event, labels=labels, settled=results.settled))
    elif chosen or skipped:
        event, labels = await post(target, [c for c in comments if key(c) not in live.posted], settled, event, body, labels)
        record.update(status="published", published=len(comments), event=event, labels=labels)
    print(pull.path, sha[:8], len(comments), "findings", "live" if publish else "dry run", flush=True)
    target.store.complete((target.key, target.run_id), target.scope, sha)


def explained(pull, sha, finding):
    """A closed finding with the change that fixed it and the commit that made that change."""
    fix = shown_fix(finding["since"] or [], finding, finding["evidence"]) if finding["outcome"] == "fixed" else None
    return dict(finding, fix=fix, fixed_by=fix and fix["line"] and pull.commit_of(sha, fix["path"], fix["line"]))


async def announce(target):
    """Say that a review has started, in the comment that will hold its result. Return that comment."""
    await coordinator.guard()
    body = presentation.started(target.sha, target.shown)
    try:
        if not target.overview:
            return target.pull.comment(body)
        target.pull.edit_comment(target.overview["id"], body)
    except GitHubError as error:  # Only a courtesy, so the review goes on.
        print(target.pull.path, "start not announced", type(error).__name__, flush=True)
    return target.overview


def incremental(target, files, since, full):
    """Only the files changed since the last review and the commit it covered, or everything and None."""
    since = target.store.last_sha(target.scope) or since
    if full or not since:
        return files, None
    names = target.pull.changed_since(since, target.sha)
    return (files, None) if names is None else ([f for f in files if f["filename"] in names], since)


def agent_input(target, config, review_id, files, since):
    """The pull request plus what the repository and its team have told garmrr."""
    pull = target.pull
    pr = dict(target.pr, review_id=review_id, min_severity=config.get("min_severity", "medium"),
              exclude=config.get("exclude", []), open_findings=[], focus=target.focus,
              rules=session.file_rules(config, files), so_far=presentation.about(target.shown) if since else None)
    if not since:  # Choosing labels takes the whole pull request.
        pr["available_labels"] = pull.available_labels(config.get("labels"), pr.get("labels") or ())
    if files:
        pr["guidance"] = guidance(pull.api, pull.root, target.base, config.get("guidance", GUIDANCE))
        pr["profiles"], pr["notes"] = profiles.load(pull, target.base)
        prior, pr["rejected"] = learn(pull, target.store)
        pr["prior"] = prior[-50:]
        # A finding on this very commit cannot have been fixed yet, but a reply may show that it was wrong.
        earlier = [f for f in still_open(pull, pr) or () if f["commit"] and (f["commit"] != target.sha or f["replies"])]
        since = {commit: pull.files_since(commit, target.sha) for commit in {f["commit"] for f in earlier} - {target.sha}}
        since[target.sha] = []
        pr["open_findings"] = [dict(f, id=f"f{n}", since=since[f["commit"]]) for n, f in enumerate(earlier, 1)]
    return pr


def open_source(target, pr, files):
    """Where the agent reads the whole code. Returns the sandbox to enter, if any, and whether there is any code.

    The Sprite is deleted before the verdict is posted.
    """
    settings = Settings.load()
    if not settings.repo_tools or not files:
        return nullcontext(), False
    pull, names = target.pull, [f["filename"] for f in files]
    if settings.backend == "sprites":
        return Sandbox(pull.repo, target.base, target.sha, pr["exclude"], names, target.token, pull.text), True
    if snapshot := prepare(pull.api, pull.repo, target.base, target.sha, names, pr["exclude"]):
        pr["snapshot"] = snapshot
    return nullcontext(), bool(snapshot)


def severities(before, comments):
    """Open and new findings together, or None when the open ones are unknown and no new one decides it."""
    new = [c["severity"] for c in comments]
    if before is None:
        return ["high"] if "high" in new else None
    return [f["severity"] for f in before] + new


async def post(target, comments, settled, event, body, labels):
    """Post the verdict, and the findings that are not on GitHub yet. Return the event and labels that GitHub accepted."""
    pull = target.pull
    await coordinator.guard()
    for finding in settled:  # The reply is what counts later, so a retry after a crash between the two does both again.
        resolved = pull.resolve(finding["thread"])
        pull.reply(finding["comment"], presentation.settled(target.sha, finding, resolved, target.pr["html_url"]))
    review = dict(commit_id=target.sha, event=event, comments=[presentation.inline(c, Settings.load().edge) for c in comments])
    if event == "REQUEST_CHANGES":
        review["body"] = presentation.BLOCKED
    event = pull.review(review, [r for r in target.reviews if r.get("state") in ("APPROVED", "CHANGES_REQUESTED")])
    # Last, because its marker says that this commit is done. A retry before that repeats no finding.
    if target.overview:
        pull.edit_comment(target.overview["id"], body)
    else:
        pull.comment(body)
    return event, pull.add_labels(labels)


def show(comments, body, outcome):
    """Print what a dry run would have posted. A hosted run has no other place to read it."""
    for c in comments:
        finding = {k: c.get(k) for k in ("path", "line", "severity", "proven", "tested", "body")}
        print("dry run finding", json.dumps(finding, ensure_ascii=False), flush=True)
    print("dry run overview", body, sep="\n", flush=True)
    print("dry run verdict", json.dumps(outcome), flush=True)
