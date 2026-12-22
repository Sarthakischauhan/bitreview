"""Review a pull request: read policy and feedback, call the agent over HTTP and post one review."""

import json
import os
from collections import deque

import httpx

from garmrr.jobs import hosted
from garmrr.client.reviewer import reviewer_client

from garmrr.config import (
    GUIDANCE,
    base_context,
    batch_rules,
    commands,
    guidance,
    select,
    settings,
)
from garmrr.client.github import threads
from garmrr.client.github.app import allowed, installation_client, pages
from garmrr.client.github.feedback import learn
from garmrr.client.github.snapshot import PinnedStreams, prepare
from garmrr.client.sandbox.workspace import source
from garmrr.review.findings import review_input
from garmrr.review.models import ReviewResult
from garmrr.settings import policy
from garmrr.review.ranking import rank_comments
from garmrr.storage.runs import run_record


async def review(pr, files):
    async with reviewer_client() as client:
        response = await client.post(
            "/review",
            json={
                "title": pr["title"],
                "review_id": pr.get("review_id", ""),
                "body": pr.get("body"),
                "files": files,
                "rules": pr["rules"],
                "guidance": pr["guidance"],
                "min_severity": pr["min_severity"],
                "base_context": pr["base_context"],
                "prior": pr.get("prior", [])[-50:],
                "rejected": pr.get("rejected", []),
                "snapshot": pr.get("snapshot"),
                "exclude": pr.get("exclude", []),
            },
        )
        if response.status_code == 409:
            return None
        return ReviewResult.model_validate(response.raise_for_status().json()).model_dump(exclude_none=True)


async def process(api, db, path, pr, publish):
    if pr["draft"]:
        return
    sha = pr["head"]["sha"]
    root, number = path.rsplit("/pulls/", 1)
    thread = root + "/issues/" + number + "/comments"
    request, full, paused, helps = commands(pages(api, thread))
    if publish:
        await hosted.guard()
        answer(api, db, thread, helps)
    key = f"{publish}:{path}:{sha}:{request}"
    if db.execute("select 1 from done where id=?", (key,)).fetchone():
        return
    config = settings(api, root, pr["base"]["sha"])
    run_id = f"manual:{publish}:{path}:{request}"
    served = db.execute("select 1 from done where id=?", (run_id,)).fetchone()
    fresh = request and not served
    if (paused or not config.get("automatic", True)) and not fresh:
        return
    marker = f"<!-- garmrr:{sha}:{request} -->"
    if publish and any(
        (r.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]
        and any(m in (r["body"] or "") for m in (marker, marker.replace("garmrr:", "bitreview:")))
        for r in pages(api, path + "/reviews")
    ):
        with db:
            db.execute("insert or ignore into done values (?)", (key,))
        return
    with run_record(db, path, sha) as record:
        await run_review(
            api, db, path, pr, publish, root, sha, config, fresh and full, marker, key, run_id, record
        )


async def run_review(api, db, path, pr, publish, root, sha, config, force_full, marker, key, run_id, record):
    pr = dict(pr, review_id=record["id"])
    files = list(pages(api, path + "/files"))
    state = f"{publish}:{path}"
    scope, since = incremental(api, db, root, state, sha, files, force_full)
    batches, skipped, excluded = select(scope, config)
    pr = dict(pr, min_severity=config.get("min_severity", "medium"))
    pr["exclude"] = config.get("exclude", [])
    comments = []
    summaries = []
    suppressed = record["suppressed"]
    warnings = set()
    if batches:
        paths = config.get("guidance", GUIDANCE)
        pr["guidance"] = guidance(api, root, pr["base"]["sha"], paths)
        pr["rejected"] = learn(api, db, root, path, pages, pr.setdefault("prior", []))
    tools = os.getenv("REPO_TOOLS") == "true" and bool(batches)
    remote = tools and hosted.enabled()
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
    while pending:
        if limits.worker.batches and len(record["batches"]) >= limits.worker.batches:
            skipped += sum(map(len, pending))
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
        if remote:
            streams = PinnedStreams(api, root, pr, [f["filename"] for f in batch])
            token = source.set(streams)
            try:
                report = await review(pr, batch)
            finally:
                source.reset(token)
        else:
            report = await review(pr, batch)
        if report is None:
            record["status"] = "cancelled"
            return
        for stage in report.get("stages", []):
            usage = stage.get("usage") or {}
            print("usage", stage.get("model"), stage["stage"], "input", usage.get("prompt_tokens"),
                  "output", usage.get("completion_tokens"), flush=True)
        record["batches"].append({k: report.get(k) for k in ("detected", "verified", "coverage", "stages")})
        record["batches"][-1]["rejections"] = [
            {k: r.get(k) for k in ("line", "path", "verdict")} for r in report.get("rejected", [])
        ]
        summaries.append("- " + report["summary"])
        warnings.add((report.get("coverage") or {}).get("warning"))
        comments.extend(report["comments"])
        suppressed.extend(report.get("suppressed", []))
    if publish and comments:
        fresh_comments = unseen(api, path, comments)
        suppressed.extend(
            dict(path=c["path"], line=c["line"], reason="already_posted")
            for c in comments
            if c not in fresh_comments
        )
        comments = fresh_comments
    comments = rank_comments(comments)
    if suppressed:
        print(path, "suppressed", suppressed, flush=True)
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
    record.update(eligible=len(comments), status="dry_run" if not publish else "skipped")
    if publish and (batches or skipped):
        await hosted.guard()
        api.post(
            path + "/reviews",
            json=dict(
                commit_id=sha,
                event="COMMENT",
                body="\n".join([marker, "## Garmr", coverage, *([] if comments else ["", *summaries])]),
                comments=[{k: v for k, v in c.items() if k not in {"severity", "legacy_body"}} for c in comments],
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
    with db:
        db.execute("insert into done values (?)", (key,))
        db.execute("insert or ignore into done values (?)", (run_id,))
        db.execute("insert or replace into reviewed values (?,?)", (state, sha))


HELP = """Garmr commands, posted as a whole top-level PR comment:
- `/garmrr` or `/garmrr review`: review commits added since the last review now
- `/garmrr full`: review the whole PR diff now
- `/garmrr pause` and `/garmrr resume`: stop or restart automatic reviews
- `/garmrr help`: show this list

`/garmr` works as a shorter alias."""


def answer(api, db, thread, helps):
    db.execute("create table if not exists helped (id integer primary key)")
    seen = "select 1 from helped where id=?"
    pending = [i for i in helps if not db.execute(seen, (i,)).fetchone()]
    if pending:
        api.post(thread, json={"body": HELP}).raise_for_status()
        with db:
            db.executemany("insert into helped values (?)", [(i,) for i in pending])


def incremental(api, db, root, key, sha, files, full):
    db.execute("create table if not exists reviewed (path text primary key, sha text)")
    row = db.execute("select sha from reviewed where path=?", (key,)).fetchone()
    if full or not row:
        return files, None
    try:
        compare = api.get(f"{root}/compare/{row[0]}...{sha}").raise_for_status().json()
    except httpx.HTTPError:
        return files, None
    names = {f["filename"] for f in compare.get("files", [])}
    if compare.get("status") != "ahead" or len(names) >= 300:
        return files, None
    return [f for f in files if f["filename"] in names], row[0]


def unseen(api, path, comments):
    def identity(c):
        body = c["body"].removeprefix("**High** · ").removeprefix("**Medium** · ")
        return c["path"], c.get("line"), body

    posted = {
        identity(c)
        for c in pages(api, path + "/comments")
        if (c.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]
    }
    return [c for c in comments if identity(c) not in posted
            and (c["path"], c["line"], c.get("legacy_body")) not in posted]


async def handle(db, job, transport=None):
    installation, repo, number, kind = job
    if not allowed(installation):
        return
    publish = os.getenv("PUBLISH") == "true"
    path = f"/repos/{repo}/pulls/{number}"
    with installation_client(installation, transport) as api:
        pr = api.get(path).raise_for_status().json()
        lease = hosted.active.get()
        if lease and lease.sha and lease.sha != pr["head"]["sha"]:
            return
        if lease and lease.sha and kind == "review":
            def current():
                latest = api.get(path).raise_for_status().json()
                return latest["state"] == "open" and latest["head"]["sha"] == pr["head"]["sha"]
            lease.current = current
        if kind == "review":
            await process(api, db, path, pr, publish)
        else:
            await threads.answer(api, db, path, pr, publish, pages(api, path + "/comments"))
