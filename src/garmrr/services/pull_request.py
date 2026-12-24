"""Decide whether a pull request needs a review, run it and post the result."""

import json
import os
import time
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from typing import Any, Callable

import httpx

from garmrr.adapters import coordinator, tracing
from garmrr.adapters.github.auth import allowed, clone_token, installation_client, pages
from garmrr.adapters.github.content import GUIDANCE, available_labels, describe_renames, guidance, load_config
from garmrr.adapters.github.reviews import apply_labels, post, save_overview, withdraw
from garmrr.adapters.github.snapshot import prepare
from garmrr.adapters.tracing import annotate, span
from garmrr.agent.tools.label import MOST as MOST_LABELS
from garmrr.models import presentation, verdict
from garmrr.models.commands import TRUSTED, commands, helped, review_markers
from garmrr.models.comment import rank
from garmrr.repositories.reviews import Reviews
from garmrr.services import threads
from garmrr.services.batch_review import review_batches, select
from garmrr.services.feedback import learn, still_open
from garmrr.services.sandbox import Sandbox
from garmrr.settings import Settings


@dataclass(frozen=True)
class Pull:
    """One pull request at one commit, and the command that asked for this review, or 0."""

    api: httpx.Client
    store: Reviews
    path: str
    pr: dict[str, Any]
    publish: bool
    token: Callable
    request: int
    reviews: list  # garmrr's own earlier reviews
    overview: dict | None  # the comment that is kept up to date

    @property
    def root(self):
        return self.path.rsplit("/pulls/", 1)[0]

    @property
    def repo(self):
        return self.root.removeprefix("/repos/")

    @property
    def sha(self):
        return self.pr["head"]["sha"]

    @property
    def base(self):
        return self.pr["base"]["sha"]

    @property
    def state(self):
        return f"{self.publish}:{self.path}"

    @property
    def key(self):
        return f"{self.state}:{self.sha}:{self.request}"

    @property
    def run_id(self):
        return f"manual:{self.state}:{self.request}"

    @property
    def marker(self):
        return f"<!-- garmrr:{self.sha}:{self.request} -->"


async def process(api, store, path, pr, publish, token=nullcontext):
    """Check everything that can stop a review before spending anything on it."""
    reviews = await own_reviews(api, path, pr["head"]["sha"]) if publish else []
    if pr["draft"]:
        return
    root, number = path.rsplit("/pulls/", 1)
    thread = f"{root}/issues/{number}/comments"
    comments = list(pages(api, thread))
    request, full, paused, helps = commands(comments + replies(api, path))
    # GitHub is the durable record. The local database can vanish when a host restarts.
    markers, overview = [], None
    if publish:
        help_reply(api, store, thread, set(helps) - helped(ours(comments)))
        overview = next((c for c in reversed(comments) if review_markers(ours([c]))), None)
        # Reviews from before the overview had its own comment carry markers too.
        markers = review_markers([r.get("body") or "" for r in reviews] + ours([overview] if overview else []))
    pull = Pull(api, store, path, pr, publish, token, request, reviews, overview)
    if store.is_done(pull.key):
        return
    config = load_config(api, root, pull.base)
    served = store.is_done(pull.run_id) or request in {r for _, r in markers}
    fresh = request and not served
    if (paused or not config.get("automatic", True)) and not fresh:
        return
    # Anyone can open a pull request on a public repository, but only the team decides to spend on it.
    if pr.get("author_association") not in TRUSTED and not fresh:
        print(path, "not reviewed: the author is outside the team. A collaborator can comment /garmrr", flush=True)
        return
    if (pull.sha, request) in markers:
        store.mark_done(pull.key)
        return
    name = f"{pull.repo}#{number}"
    with store.run(path, pull.sha) as record, span(
        "garmrr.pull_request", "chain", **tracing.pull_request(path, pr, publish), review_id=record["id"]
    ) as observation:
        annotate(observation, input={"pull_request": name, "sha": pull.sha, "title": pr.get("title"), "publish": publish})
        await run_review(pull, config, record, since=markers[-1][0] if markers else None, full=fresh and full)
        annotate(observation, output={k: record.get(k) for k in ("status", "published", "verdict", "event", "labels", "comments")})


def replies(api, path):
    """Comments on the diff, which may hold commands too. A review can go ahead without them."""
    try:
        return list(pages(api, path + "/comments"))
    except httpx.HTTPError as error:
        print(path, "replies not read", type(error).__name__, flush=True)
        return []


async def own_reviews(api, path, sha):
    """garmrr's earlier reviews. An approval covers one commit, so older ones are taken back
    before anything can stop the next review."""
    await coordinator.guard()
    reviews = [r for r in pages(api, path + "/reviews") if (r.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]]
    old = [r for r in reviews if r.get("state") == "APPROVED" and r.get("commit_id") != sha]
    withdraw(api, path, old, "New commits arrived after this approval.")
    # Keep them in the history, which says what was already reviewed.
    return [dict(r, state="DISMISSED") if r in old else r for r in reviews]


async def run_review(pull, config, record, since, full):
    started = time.monotonic()
    api, path = pull.api, pull.path
    shown = (pull.overview or {}).get("body") or ""
    files = list(pages(api, path + "/files"))
    describe_renames(api, pull.root, pull.base, pull.sha, files)
    scope, since = incremental(api, pull.root, pull.store.last_sha(pull.state) or since, pull.sha, files, full)
    batches, skipped, excluded = select(scope, config)
    pr = agent_input(pull, config, record["id"], batches, since)
    names = [f["filename"] for b in batches for f in b]
    tools = os.getenv("REPO_TOOLS") == "true" and bool(batches)
    remote = tools and Settings.load().backend == "sprites"
    if tools and not remote and (
        snapshot := prepare(api, pull.root, pull.repo, pull.base, pull.sha, names, pr["exclude"])
    ):
        pr["snapshot"] = snapshot
    # One Sprite serves every batch and is deleted before anything is posted.
    machine = Sandbox(pull.repo, pull.base, pull.sha, pr["exclude"], names, pull.token) if remote else nullcontext()
    async with machine as sandbox:
        results = await review_batches(api, pull.root, path, pr, batches, config, sandbox, started, record["batches"],
                                       presentation.about(shown) if since else (None, None))
    comments = rank(unseen(api, path, results.comments) if pull.publish and results.comments else results.comments)
    current = None if results.stale else api.get(path).raise_for_status().json()
    if not current or current["head"]["sha"] != pull.sha or current["state"] != "open" or current["draft"]:
        record["status"] = "stale"
        return

    skipped += results.skipped + max(0, current.get("changed_files", len(files)) - len(files))
    incomplete = bool(skipped or results.warnings)
    whole_code = remote or bool(pr.get("snapshot"))
    earlier = verdict.completed([r.get("body") or "" for r in pull.reviews] + [shown])
    complete = bool(results.reviewed and whole_code and not (incomplete or excluded) and (not since or since in earlier))
    coverage = [f"{results.reviewed} file{'s' * (results.reviewed != 1)} sniffed", f"{excluded} excluded", f"{skipped} skipped"]
    if since:
        coverage.append(f"incremental since {since[:7]}")
    if tools and not whole_code:
        coverage.append("repository tools unavailable, patch-only review")
    coverage += sorted(results.warnings)

    before = still_open(api, path, pr)
    decision = verdict.decide(severities(before, comments), complete)
    event = verdict.event(decision, config, pr)
    offered = {label["name"] for label in pr.get("available_labels") or ()}
    labels = [] if incomplete else [name for name in results.labels if name in offered][:MOST_LABELS]
    record.update(eligible=len(comments), status="skipped" if pull.publish else "dry_run", comments=comments,
                  verdict=decision, event=event, labels=labels)
    body = presentation.overview(
        pull.marker + verdict.COMPLETE * complete, rank(comments + (before or [])), results.summary, results.explanation,
        results.reviewed, incomplete, [f"as of {pull.sha[:7]}", *coverage], decision, before is not None)
    if not pull.publish:
        show(comments)
        print("dry run overview", body, sep="\n", flush=True)
        print("dry run verdict", json.dumps(dict(verdict=decision, event=event, labels=labels)), flush=True)
    elif batches or skipped:
        await coordinator.guard()
        event = post(
            api, path,
            dict(commit_id=pull.sha, event=event, comments=[presentation.inline(c) for c in comments],
                 **({"body": presentation.VERDICTS["block"]} if event == "REQUEST_CHANGES" else {})),
            [r for r in pull.reviews if r.get("state") in ("APPROVED", "CHANGES_REQUESTED")],
        )
        # Last, because its marker says that this commit is done. A retry before that repeats no finding.
        save_overview(api, path, (pull.overview or {}).get("id"), body)
        labels = apply_labels(api, path, labels) if labels else []
        record.update(status="published", published=len(comments), event=event, labels=labels)
    print(path, pull.sha[:8], len(comments), "findings", "live" if pull.publish else "dry run", flush=True)
    pull.store.complete((pull.key, pull.run_id), pull.state, pull.sha)


def agent_input(pull, config, review_id, batches, since):
    """The pull request plus what the repository and its team have told garmrr."""
    api, root = pull.api, pull.root
    pr = dict(pull.pr, review_id=review_id, min_severity=config.get("min_severity", "medium"),
              exclude=config.get("exclude", []))
    if not since:  # Choosing labels takes the whole pull request.
        pr["available_labels"] = available_labels(api, root, config.get("labels"), pr.get("labels") or ())
    if batches:
        pr["guidance"] = guidance(api, root, pull.base, config.get("guidance", GUIDANCE))
        prior = []
        pr["rejected"] = learn(api, pull.store, root, pull.path, prior)
        pr["prior"] = prior[-50:]
    return pr


def severities(before, comments):
    """Open and new findings together, or None when the open ones are unknown and no new one decides it."""
    new = [c["severity"] for c in comments]
    if before is None:
        return ["high"] if "high" in new else None
    return [f["severity"] for f in before] + new


def show(comments):
    """Print what a dry run would have posted. A hosted run has no other place to read it."""
    for c in comments:
        finding = {k: c.get(k) for k in ("path", "line", "severity", "proven", "tested", "body")}
        print("dry run finding", json.dumps(finding, ensure_ascii=False), flush=True)


def help_reply(api, store, thread, helps):
    if pending := store.unhelped(sorted(helps)):
        marker = "".join(f"<!-- garmrr-help:{i} -->\n" for i in pending)
        api.post(thread, json={"body": marker + presentation.HELP}).raise_for_status()
        store.mark_helped(pending)


def incremental(api, root, since, sha, files, full):
    """Return only files changed since the last review, and the commit it covered."""
    if full or not since:
        return files, None
    try:
        compare = api.get(f"{root}/compare/{since}...{sha}").raise_for_status().json()
    except httpx.HTTPError:
        return files, None
    names = {f["filename"] for f in compare.get("files", [])}
    if compare.get("status") != "ahead" or len(names) >= 300:
        return files, None
    return [f for f in files if f["filename"] in names], since


def unseen(api, path, comments):
    posted = {
        (c["path"], None if c.get("subject_type") == "file" else c.get("line"), presentation.plain(c["body"]))
        for c in pages(api, path + "/comments")
        if (c.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]
    }
    return [c for c in comments if (c["path"], c["line"], presentation.plain(c["body"])) not in posted]


def ours(items):
    return [i.get("body") or "" for i in items if (i.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]]


async def handle(db, job, transport=None):
    installation, repo, number, kind = job
    if not allowed(installation):
        return
    publish = os.getenv("PUBLISH") == "true"
    path = f"/repos/{repo}/pulls/{number}"
    store = Reviews(db)
    with installation_client(installation, transport) as api:
        pr = api.get(path).raise_for_status().json()
        held = coordinator.active.get()
        if held and held.sha and held.sha != pr["head"]["sha"]:
            return
        if held and held.sha and kind == "review":
            def current():
                latest = api.get(path).raise_for_status().json()
                return latest["state"] == "open" and latest["head"]["sha"] == pr["head"]["sha"]
            held.current = current
        if kind == "review":
            await process(api, store, path, pr, publish, token=partial(clone_token, installation, repo, transport))
        else:
            await threads.answer(api, store, path, pr, publish, pages(api, path + "/comments"))
