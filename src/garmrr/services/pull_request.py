"""Decide whether a pull request needs a review, run it and post the result."""

import json
import os
import time
from contextlib import nullcontext
from functools import partial

import httpx

from garmrr.adapters import coordinator
from garmrr.adapters.github.auth import allowed, clone_token, installation_client, pages
from garmrr.adapters.github.content import GUIDANCE, available_labels, guidance, load_config
from garmrr.adapters.github.snapshot import prepare
from garmrr.adapters.tracing import annotate, span
from garmrr.models.comment import rank
from garmrr.repositories.reviews import Reviews
from garmrr.agent.tools.label import MOST as MOST_LABELS
from garmrr.services import presentation, threads, verdict
from garmrr.services.batch_review import review_batches
from garmrr.services.batching import select
from garmrr.services.commands import TRUSTED, commands, helped, review_markers
from garmrr.services.feedback import learn
from garmrr.services.sandbox import Sandbox
from garmrr.settings import Settings


async def process(api, store, path, pr, publish, token=nullcontext):
    if pr["draft"]:
        return
    sha = pr["head"]["sha"]
    root, number = path.rsplit("/pulls/", 1)
    thread = root + "/issues/" + number + "/comments"
    comments = list(pages(api, thread))
    request, full, paused, helps = commands(comments)
    # GitHub is the durable record. The local database can vanish when a host restarts.
    markers, reviews = [], []
    if publish:
        await coordinator.guard()
        help_reply(api, store, thread, set(helps) - helped(ours(comments)))
        reviews = [r for r in pages(api, path + "/reviews") if (r.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]]
        markers = review_markers([r.get("body") or "" for r in reviews])
        # An approval covers one commit. Take it back before anything below can stop the next review.
        old = [r for r in reviews if r.get("state") == "APPROVED" and r.get("commit_id") != sha]
        verdict.withdraw(api, path, old, "New commits arrived after this approval.")
        reviews = [r for r in reviews if r not in old]
    key = f"{publish}:{path}:{sha}:{request}"
    if store.is_done(key):
        return
    config = load_config(api, root, pr["base"]["sha"])
    run_id = f"manual:{publish}:{path}:{request}"
    served = store.is_done(run_id) or request in {r for _, r in markers}
    fresh = request and not served
    if (paused or not config.get("automatic", True)) and not fresh:
        return
    # Anyone can open a pull request on a public repository, but only the team decides to spend on it.
    if pr.get("author_association") not in TRUSTED and not fresh:
        print(path, "not reviewed: the author is outside the team. A collaborator can comment /garmrr", flush=True)
        return
    marker = f"<!-- garmrr:{sha}:{request} -->"
    if (sha, request) in markers:
        store.mark_done(key)
        return
    name = path.removeprefix("/repos/").replace("/pulls/", "#")
    with store.run(path, sha) as record, span(
        "garmrr.pull_request", "chain", session=name, review_id=record["id"]
    ) as observation:
        annotate(observation, input={"pull_request": name, "sha": sha, "title": pr.get("title"), "publish": publish})
        await run_review(
            api, store, path, pr, publish, root, sha, config, fresh and full, marker, key, run_id, record,
            markers[-1][0] if markers else None, token, reviews,
        )
        annotate(observation, output={k: record.get(k) for k in ("status", "published", "verdict", "event", "labels", "comments")})


async def run_review(api, store, path, pr, publish, root, sha, config, force_full, marker, key, run_id, record,
                     last_published=None, token=nullcontext, reviews=()):
    started = time.monotonic()
    pr = dict(pr, review_id=record["id"])
    files = list(pages(api, path + "/files"))
    state = f"{publish}:{path}"
    scope, since = incremental(
        api, root, store.last_sha(state) or last_published, sha, files, force_full)
    batches, skipped, excluded = select(scope, config)
    pr = dict(pr, min_severity=config.get("min_severity", "medium"))
    pr["exclude"] = config.get("exclude", [])
    if not since:  # Choosing labels takes the whole pull request.
        pr["available_labels"] = available_labels(api, root, config.get("labels"), pr.get("labels") or ())
    if batches:
        paths = config.get("guidance", GUIDANCE)
        pr["guidance"] = guidance(api, root, pr["base"]["sha"], paths)
        pr["rejected"] = learn(api, store, root, path, pages, pr.setdefault("prior", []))
        pr["prior"] = pr["prior"][-50:]
    tools = os.getenv("REPO_TOOLS") == "true" and bool(batches)
    remote = tools and Settings.load().backend == "sprites"
    if tools and not remote and (
        snap := prepare(
            api,
            root,
            root.removeprefix("/repos/"),
            pr["base"]["sha"],
            sha,
            [f["filename"] for b in batches for f in b],
            pr["exclude"],
        )
    ):
        pr["snapshot"] = snap
    # One Sprite serves every batch and is deleted before anything is posted.
    machine = Sandbox(root.removeprefix("/repos/"), pr["base"]["sha"], sha, pr["exclude"],
                      [f["filename"] for b in batches for f in b], token) if remote else nullcontext()
    async with machine as sandbox:
        results = await review_batches(api, root, path, pr, batches, config, sandbox, started, record["batches"])
    if results.stale:
        record["status"] = "stale"
        return
    comments = results.comments
    if publish and comments:
        comments = unseen(api, path, comments)
    comments = rank(comments)
    current = api.get(path).raise_for_status().json()
    if current["head"]["sha"] != sha or current["state"] != "open" or current["draft"]:
        record["status"] = "stale"
        return
    skipped += results.skipped + max(0, current.get("changed_files", len(files)) - len(files))
    coverage = [f"{results.reviewed} file{'s' * (results.reviewed != 1)} sniffed", f"{excluded} excluded", f"{skipped} skipped"]
    if since:
        coverage.append(f"incremental since {since[:7]}")
    if tools and not remote and not pr.get("snapshot"):
        coverage.append("repository tools unavailable, patch-only review")
    coverage += sorted(results.warnings)
    earlier = verdict.completed([r.get("body") or "" for r in reviews])
    complete = bool(results.reviewed and (remote or pr.get("snapshot")) and not (skipped or excluded or results.warnings)
                    and (not since or since in earlier))
    before = verdict.still_open(api, path, pr)
    severities = None if before is None else before + [c["severity"] for c in comments]
    if before is None and any(c["severity"] == "high" for c in comments):
        severities = ["high"]
    decision = verdict.decide(severities, complete)
    event = verdict.event(decision, config, pr)
    offered = {label["name"] for label in pr.get("available_labels") or ()}
    labels = [name for name in results.labels if name in offered][:MOST_LABELS]
    record.update(eligible=len(comments), status="dry_run" if not publish else "skipped", comments=comments,
                  verdict=decision, event=event, labels=labels)
    if not publish:
        show(comments)
        print("dry run verdict", json.dumps(dict(verdict=decision, event=event, labels=labels)), flush=True)
    if publish and (batches or skipped):
        await coordinator.guard()
        event = verdict.post(
            api, path, dict(
                commit_id=sha,
                event=event,
                body=presentation.overview(
                    marker + verdict.COMPLETE * complete, comments, results.summaries, results.diagrams, results.reviewed,
                    bool(skipped or results.warnings), coverage, decision),
                comments=[presentation.inline(c) for c in comments],
            ),
        )
        if event == "COMMENT":  # An approval or block replaces the earlier one, a comment does not.
            verdict.withdraw(api, path, [r for r in reviews if r.get("state") in ("APPROVED", "CHANGES_REQUESTED")],
                             "Replaced by a newer review.")
        labels = verdict.apply_labels(api, path, labels) if labels else []
        record.update(status="published", published=len(comments), event=event, labels=labels)
    print(
        path,
        sha[:8],
        len(comments),
        "findings",
        "live" if publish else "dry run",
        flush=True,
    )
    store.complete((key, run_id), state, sha)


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
        (c["path"], c.get("line"), presentation.plain(c["body"]))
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
