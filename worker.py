import asyncio
import os
import sqlite3
import time
from pathlib import Path

import httpx
import jwt

import chat
from learning import learn
from policy import (
    GUIDANCE,
    base_context,
    batch_rules,
    commands,
    guidance,
    select,
    settings,
)


async def review(pr, files):
    async with httpx.AsyncClient(timeout=260) as client:
        response = await client.post(
            "http://agent:8000/review",
            json={
                "title": pr["title"],
                "body": pr.get("body"),
                "files": files,
                "rules": pr["rules"],
                "guidance": pr["guidance"],
                "min_severity": pr["min_severity"],
                "base_context": pr["base_context"],
                "rejected": pr.get("rejected", []),
            },
        )
        return response.raise_for_status().json()


def app_token():
    now = int(time.time())
    key = Path("/run/app.pem").read_text()
    return jwt.encode(
        dict(iat=now - 60, exp=now + 540, iss=os.environ["APP_ID"]),
        key,
        algorithm="RS256",
    )


def client(token, transport=None):
    return httpx.Client(
        base_url="https://api.github.com",
        headers={"Authorization": "Bearer " + token},
        timeout=30,
        transport=transport,
    )


def installations(app):
    ids = os.getenv("INSTALLATION_ID", "").split(",")
    allow = {int(i) for i in ids if i.strip()}
    for item in pages(app, "/app/installations"):
        if not item.get("suspended_at") and (not allow or item["id"] in allow):
            yield item["id"]


def pages(api, path, field=None):
    page = 1
    while True:
        response = api.get(
            path, params=dict(per_page=100, page=page)
        ).raise_for_status()
        data = response.json()
        yield from data[field] if field else data
        if "next" not in response.links:
            break
        page += 1


async def process(api, db, path, pr, publish):
    if pr["draft"]:
        return
    sha = pr["head"]["sha"]
    root, number = path.rsplit("/pulls/", 1)
    thread = root + "/issues/" + number + "/comments"
    request, full, paused, helps = commands(pages(api, thread))
    if publish:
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
    marker = f"<!-- bitreview:{sha}:{request} -->"
    if publish and any(
        (r.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]
        and marker in (r["body"] or "")
        for r in pages(api, path + "/reviews")
    ):
        with db:
            db.execute("insert or ignore into done values (?)", (key,))
        return
    files = list(pages(api, path + "/files"))
    state = f"{publish}:{path}"
    scope, since = incremental(api, db, root, state, sha, files, fresh and full)
    batches, skipped, excluded = select(scope, config)
    pr = dict(pr, min_severity=config.get("min_severity", "medium"))
    db.execute("create table if not exists attempts(id text primary key, n integer)")
    with db:
        if not db.execute(
            "insert into attempts values (?,1) on conflict(id) do update set n=n+1 where n<3",
            (key,),
        ).rowcount:
            print(path, "retry limit reached", flush=True)
            return
    comments = []
    summaries = []
    if batches:
        paths = config.get("guidance", GUIDANCE)
        pr["guidance"] = guidance(api, root, pr["base"]["sha"], paths)
        pr["rejected"] = learn(api, db, root, path, pages)
    for batch in batches:
        pr["rules"] = batch_rules(config, batch)
        pr["base_context"] = base_context(api, root, pr["base"]["sha"], batch)
        report = await review(pr, batch)
        summaries.append("- " + report["summary"])
        comments.extend(report["comments"])
    if publish and comments:
        comments = unseen(api, path, comments)
    comments.sort(key=lambda c: not c["body"].startswith("**High**"))
    comments = comments[: config.get("max_comments", 5)]
    current = api.get(path).raise_for_status().json()
    if current["head"]["sha"] != sha or current["state"] != "open" or current["draft"]:
        return
    skipped += max(0, current.get("changed_files", len(files)) - len(files))
    coverage = f"{sum(map(len, batches))} files sent for review · {excluded} excluded · {skipped} skipped · {len(comments)} findings shown"
    if since:
        coverage += f" · incremental since {since[:7]}"
    if publish and (batches or skipped):
        api.post(
            path + "/reviews",
            json=dict(
                commit_id=sha,
                event="COMMENT",
                body="\n".join([marker, "## Bitreview", coverage, "", *summaries]),
                comments=comments,
            ),
        ).raise_for_status()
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


HELP = """Bitreview commands, posted as a whole top-level PR comment:
- `/bitreview` or `/bitreview review`: review commits added since the last review now
- `/bitreview full`: review the whole PR diff now
- `/bitreview pause` and `/bitreview resume`: stop or restart automatic reviews
- `/bitreview help`: show this list"""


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
    posted = {
        (c["path"], c.get("line"), c["body"])
        for c in pages(api, path + "/comments")
        if (c.get("user") or {}).get("login") == os.environ["BOT_LOGIN"]
    }
    return [c for c in comments if (c["path"], c["line"], c["body"]) not in posted]


async def scan(api, db):
    for repo in pages(api, "/installation/repositories", "repositories"):
        root = "/repos/" + repo["full_name"] + "/pulls"
        try:
            for pr in pages(api, root):
                path = root + "/" + str(pr["number"])
                try:
                    await process(
                        api,
                        db,
                        path,
                        pr,
                        os.getenv("PUBLISH") == "true",
                    )
                except Exception as error:
                    print(path, type(error).__name__, flush=True)
                try:
                    comments = pages(api, path + "/comments")
                    publish = os.getenv("PUBLISH") == "true"
                    await chat.answer(api, db, path, pr, publish, comments)
                except Exception as error:
                    print(path, "chat", type(error).__name__, flush=True)
        except httpx.HTTPError as error:
            print(root, type(error).__name__, flush=True)


async def sweep(db, transport=None):
    with client(app_token(), transport) as app:
        for id in list(installations(app)):
            try:
                response = app.post(
                    f"/app/installations/{id}/access_tokens",
                    headers={"Authorization": "Bearer " + app_token()},
                )
                token = response.raise_for_status().json()["token"]
                with client(token, transport) as api:
                    await scan(api, db)
            except httpx.HTTPError as error:
                print("installation", id, type(error).__name__, flush=True)


async def main():
    db = sqlite3.connect(os.getenv("STATE_DB", "reviews.sqlite3"))
    db.execute("create table if not exists done (id text primary key)")
    while True:
        try:
            await sweep(db)
        except httpx.HTTPError as error:
            print("GitHub", type(error).__name__, flush=True)
        await asyncio.sleep(180)


if __name__ == "__main__":
    asyncio.run(main())
