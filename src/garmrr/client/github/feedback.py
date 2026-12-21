import os
import re

import httpx

from garmrr.contract import DISMISS, TRUSTED

DISMISSED = re.compile("|".join(map(re.escape, DISMISS)), re.I)
REJECT = {"-1", "confused"}
ACCEPT = {"+1", "heart", "hooray"}


def clean(body):
    body = re.sub(r"^\*\*(High|Medium)\*\* · ", "", body or "")
    body = re.sub(r"```suggestion\n.*?```", "", body, flags=re.S)
    return body.strip()[:400]


def learn(api, db, root, path, pages, prior=None):
    """Record team feedback on the bot's inline comments; return recent rejected bodies."""
    db.execute(
        "create table if not exists feedback(comment_id integer primary key,"
        " repo text, path text, body text, verdict text)"
    )
    repo = root.removeprefix("/repos/")
    bot = os.getenv("BOT_LOGIN")
    verdicts = {}
    mine = {}
    try:
        comments = list(pages(api, path + "/comments"))
        mine = {c["id"]: c for c in comments if (c.get("user") or {}).get("login") == bot}
        if prior is not None:
            prior.extend(
                dict(path=c["path"], line=c["line"], body=c["body"][:500])
                for c in mine.values()
                if c.get("line") and c.get("body") and not c.get("in_reply_to_id")
            )
        for c in comments:
            if (
                c.get("in_reply_to_id") in mine
                and c.get("author_association") in TRUSTED
                and DISMISSED.search(c.get("body") or "")
            ):
                verdicts[c["in_reply_to_id"]] = "rejected"
        for id in mine.keys() - verdicts.keys():
            for r in pages(api, f"{root}/pulls/comments/{id}/reactions"):
                if (r.get("user") or {}).get("login") == bot:
                    continue
                if r.get("content") in REJECT:
                    verdicts[id] = "rejected"
                    break
                if r.get("content") in ACCEPT:
                    verdicts[id] = "accepted"
    except httpx.HTTPError as error:
        print(path, "feedback", type(error).__name__, flush=True)
    with db:
        for id, verdict in verdicts.items():
            c = mine[id]
            db.execute(
                "insert into feedback values (?,?,?,?,?) on conflict(comment_id)"
                " do update set verdict=excluded.verdict",
                (id, repo, c.get("path"), clean(c.get("body")), verdict),
            )
    counts = dict(
        db.execute("select verdict, count(*) from feedback where repo=? group by verdict", (repo,)).fetchall()
    )
    print(
        path,
        "feedback",
        counts.get("accepted", 0),
        "accepted",
        counts.get("rejected", 0),
        "rejected",
        flush=True,
    )
    return [
        body
        for (body,) in db.execute(
            "select body from feedback where repo=? and verdict='rejected' order by comment_id desc limit 15",
            (repo,),
        )
    ]
