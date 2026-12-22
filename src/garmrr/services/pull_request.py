"""Review a pull request: read policy and feedback, call the agent and post one review."""

import json
import os
import time
from collections import deque
from contextlib import nullcontext
from functools import partial

import httpx

from garmrr import agent
from garmrr.adapters import coordinator
from garmrr.adapters.github.auth import allowed, clone_token, installation_client, pages
from garmrr.adapters.github.content import GUIDANCE, base_context, guidance, load_config
from garmrr.adapters.github.snapshot import prepare
from garmrr.adapters.tracing import span
from garmrr.models.comment import rank
from garmrr.models.diff import review_input
from garmrr.repositories.reviews import Reviews
from garmrr.services import threads
from garmrr.services.batching import batch_rules, select
from garmrr.services.commands import TRUSTED, commands, helped, review_markers
from garmrr.services.feedback import learn
from garmrr.services.sandbox import Sandbox
from garmrr.settings import Settings, policy


async def review(pr, files, sandbox=None, seconds=None):
    with span("garmrr.review", review_id=pr.get("review_id", "")):
        return await agent.review(Settings.load().model, pr, files, sandbox, seconds)


async def process(api, store, path, pr, publish, token=nullcontext):
    if pr["draft"]:
        return
    sha = pr["head"]["sha"]
    root, number = path.rsplit("/pulls/", 1)
    thread = root + "/issues/" + number + "/comments"
    comments = list(pages(api, thread))
    request, full, paused, helps = commands(comments)
    # GitHub is the durable record. The local database can vanish when a host restarts.
    markers = []
    if publish:
        await coordinator.guard()
        help_reply(api, store, thread, set(helps) - helped(ours(comments)))
        markers = review_markers(ours(pages(api, path + "/reviews")))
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
    with store.run(path, sha) as record:
        await run_review(
            api, store, path, pr, publish, root, sha, config, fresh and full, marker, key, run_id, record,
            markers[-1][0] if markers else None, token,
        )


async def run_review(api, store, path, pr, publish, root, sha, config, force_full, marker, key, run_id, record,
                     last_published=None, token=nullcontext):
    started = time.monotonic()
    pr = dict(pr, review_id=record["id"])
    files = list(pages(api, path + "/files"))
    state = f"{publish}:{path}"
    scope, since = incremental(
        api, root, store.last_sha(state) or last_published, sha, files, force_full)
    batches, skipped, excluded = select(scope, config)
    pr = dict(pr, min_severity=config.get("min_severity", "medium"))
    pr["exclude"] = config.get("exclude", [])
    comments = []
    summaries = []
    warnings = set()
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
    pending = deque(batches)
    reviewed_files = 0
    limits = policy()
    limit = limits.request_chars
    # One Sprite serves every batch and is deleted before anything is posted.
    machine = Sandbox(root.removeprefix("/repos/"), pr["base"]["sha"], sha, pr["exclude"],
                       [f["filename"] for b in batches for f in b], token) if remote else nullcontext()
    async with machine as sandbox:
        while pending:
            if limits.worker.batches and len(record["batches"]) >= limits.worker.batches:
                skipped += sum(map(len, pending))
                break
            seconds = limits.worker.review_seconds
            if seconds is not None:
                seconds -= time.monotonic() - started
                if seconds <= 0:
                    skipped += sum(map(len, pending))
                    warnings.add("time limit reached, showing what was found so far")
                    break
            batch = pending.popleft()
            if reviewed_files and api.get(path).raise_for_status().json()["head"]["sha"] != sha:
                record["status"] = "stale"
                return
            pr["rules"] = batch_rules(config, batch)
            pr["base_context"] = base_context(api, root, pr["base"]["sha"], batch)
            if limit and len(json.dumps(review_input(pr, batch)[0])) > limit:
                if len(batch) == 1:
                    skipped += 1
                    warnings.add("request size limit exceeded")
                else:
                    mid = len(batch) // 2
                    pending.extendleft((batch[mid:], batch[:mid]))
                continue
            reviewed_files += len(batch)
            report = await review(pr, batch, sandbox, seconds)
            if report.get("stopped"):
                warnings.add(f"stopped at {report['stopped']}, showing what was found so far")
            session = report.get("session") or {}
            usage = session.get("usage") or {}
            print("usage", session.get("model"), "input", usage.get("prompt_tokens"),
                  "output", usage.get("completion_tokens"), flush=True)
            record["batches"].append({k: report.get(k) for k in ("rejected", "coverage", "session", "stopped")})
            summaries.append("- " + report["summary"])
            warnings.add((report.get("coverage") or {}).get("warning"))
            comments.extend(report["comments"])
    if publish and comments:
        comments = unseen(api, path, comments)
    comments = rank(comments)
    current = api.get(path).raise_for_status().json()
    if current["head"]["sha"] != sha or current["state"] != "open" or current["draft"]:
        record["status"] = "stale"
        return
    skipped += max(0, current.get("changed_files", len(files)) - len(files))
    coverage = f"{reviewed_files} files sent for review · {excluded} excluded · {skipped} skipped · {len(comments)} findings shown"
    if since:
        coverage += f" · incremental since {since[:7]}"
    if tools and not remote and not pr.get("snapshot"):
        coverage += " · repository tools unavailable, patch-only review"
    coverage += "".join(f" · {w}" for w in sorted(warnings - {None}))
    record.update(eligible=len(comments), status="dry_run" if not publish else "skipped", comments=comments)
    if not publish:
        # Hosted dry runs have no other place to read what would have been posted.
        for c in comments:
            print("dry run finding", json.dumps({k: c.get(k) for k in ("path", "line", "severity", "proven", "body")},
                                                ensure_ascii=False), flush=True)
    if publish and (batches or skipped):
        await coordinator.guard()
        api.post(
            path + "/reviews",
            json=dict(
                commit_id=sha,
                event="COMMENT",
                body="\n".join([marker, "## Garmr", coverage, *([] if comments else ["", *summaries])]),
                comments=[{k: v for k, v in c.items() if k not in {"severity", "proven"}} for c in comments],
            ),
        ).raise_for_status()
        record.update(status="published", published=len(comments))
    print(
        path,
        sha[:8],
        len(comments),
        "findings",
        "live" if publish else "dry run",
        flush=True,
    )
    store.complete((key, run_id), state, sha)


HELP = """Garmr commands, posted as a whole top-level PR comment:
- `/garmrr` or `/garmrr review`: review commits added since the last review now
- `/garmrr full`: review the whole PR diff now
- `/garmrr pause` and `/garmrr resume`: stop or restart automatic reviews
- `/garmrr help`: show this list

`/garmr` works as a shorter alias."""


def help_reply(api, store, thread, helps):
    if pending := store.unhelped(sorted(helps)):
        marker = "".join(f"<!-- garmrr-help:{i} -->\n" for i in pending)
        api.post(thread, json={"body": marker + HELP}).raise_for_status()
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
        (c["path"], c.get("line"), c["body"])
        for c in pages(api, path + "/comments")
        if (c.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]
    }
    return [c for c in comments if (c["path"], c["line"], c["body"]) not in posted]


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
