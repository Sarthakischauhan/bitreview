import os
import re

from garmrr.client.reviewer import reviewer_client

from garmrr.jobs.hosted import guard
from garmrr.review.secrets import redact
from garmrr.contract import DISMISS, TRUSTED

FALLBACK = "I couldn't produce a safe answer for this thread."


async def ask(payload):
    async with reviewer_client() as client:
        response = await client.post("/answer", json=payload)
        return response.raise_for_status().json()


def pending(comments, bot):
    threads = {}
    for c in sorted(comments, key=lambda c: c["id"]):
        threads.setdefault(c.get("in_reply_to_id") or c["id"], []).append(c)
    for root_id, thread in threads.items():
        root, last = thread[0], thread[-1]
        user = last.get("user") or {}
        text = " ".join((last.get("body") or "").lower().split()).strip(" .!")
        if (
            root["id"] == root_id
            and (root.get("user") or {}).get("login") == bot
            and last is not root
            and last.get("author_association") in TRUSTED
            and user.get("login") != bot
            and user.get("type") != "Bot"
            and text
            and text not in DISMISS
        ):
            yield root, thread


async def answer(api, db, path, pr, publish, comments):
    if pr["draft"] or pr.get("state", "open") != "open":
        return
    bot = os.environ["BOT_LOGIN"]
    db.execute("create table if not exists answered(id integer primary key)")
    done = 0
    for root, thread in pending(comments, bot):
        last = thread[-1]
        if done == 3:
            break
        if db.execute("select 1 from answered where id=?", (last["id"],)).fetchone():
            continue
        done += 1
        try:
            messages = [root, *thread[1:][-7:]]
            result = await ask(
                dict(
                    question=(last.get("body") or "")[:2000],
                    thread=[
                        dict(
                            role="reviewer" if m is root else "user",
                            body=(m.get("body") or "")[:2000],
                        )
                        for m in messages
                    ],
                    path=root.get("path"),
                    diff_hunk=(root.get("diff_hunk") or "")[:4000],
                    title=pr["title"],
                )
            )
            text = result.get("answer")
            if not isinstance(text, str) or not text.strip():
                text = FALLBACK
            text = redact(text)
            if re.search(r"@|://|www\.|[<>]", text, re.I):
                text = FALLBACK
            if publish:
                await guard()
                api.post(
                    f"{path}/comments/{root['id']}/replies", json={"body": text.strip()}
                ).raise_for_status()
            with db:
                db.execute("insert or ignore into answered values (?)", (last["id"],))
            print(path, "answered", last["id"], "live" if publish else "dry run", flush=True)
        except Exception as error:
            print(path, "thread", root["id"], type(error).__name__, flush=True)
