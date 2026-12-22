import os
import re

import httpx

from garmrr.services.commands import DISMISS, TRUSTED
from garmrr.services.presentation import plain

DISMISSED = re.compile("|".join(map(re.escape, DISMISS)), re.I)
REJECT = {"-1", "confused"}
ACCEPT = {"+1", "heart", "hooray"}


def clean(body):
    body = re.sub(r"^\*\*(High|Medium)\*\* · ", "", plain(body))
    body = re.sub(r"```suggestion\n.*?```", "", body, flags=re.S)
    return body.strip()[:400]


def learn(api, store, root, path, pages, prior=None):
    """Record team feedback on the bot's inline comments; return recent rejected bodies."""
    repo = root.removeprefix("/repos/")
    bot = os.getenv("BOT_LOGIN")
    verdicts = {}
    mine = {}
    try:
        comments = list(pages(api, path + "/comments"))
        mine = {c["id"]: c for c in comments if (c.get("user") or {}).get("login") == bot}
        if prior is not None:
            prior.extend(
                dict(path=c["path"], line=c["line"], body=plain(c["body"])[:500])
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
    store.save_feedback(repo, [
        (id, mine[id].get("path"), clean(mine[id].get("body")), verdict) for id, verdict in verdicts.items()
    ])
    counts = store.feedback_counts(repo)
    print(path, "feedback", counts.get("accepted", 0), "accepted", counts.get("rejected", 0), "rejected", flush=True)
    return store.rejected(repo)
