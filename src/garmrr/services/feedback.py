"""Read how people responded to earlier findings: what they rejected and what is still open."""

import os
import re
from functools import cache, partial

import httpx

from garmrr.adapters.github.auth import pages
from garmrr.adapters.github.reviews import can_write, review_threads
from garmrr.models.commands import DISMISS, TRUSTED
from garmrr.models.presentation import plain, posted

DISMISSED = re.compile("|".join(map(re.escape, DISMISS)), re.I)
REJECT = {"-1", "confused"}
ACCEPT = {"+1", "heart", "hooray"}


def clean(body):
    body = re.sub(r"^\*\*(High|Medium)\*\* · ", "", plain(body))
    body = re.sub(r"```suggestion\n.*?```", "", body, flags=re.S)
    return body.strip()[:400]


def learn(api, store, root, path, prior=None):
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
                dict(path=c["path"], line=c.get("line"), body=plain(c["body"])[:500])
                for c in mine.values()
                if (c.get("line") or c.get("subject_type") == "file") and c.get("body") and not c.get("in_reply_to_id")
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


def still_open(api, path, pr):
    """Earlier findings nobody has dealt with, or None if GitHub could not say.

    Anyone can react on a public repository and authors can resolve threads on their own pull request,
    so only people who can write to the repository count.
    """
    root, number = path.rsplit("/pulls/", 1)
    bot = os.environ["BOT_LOGIN"].removesuffix("[bot]")
    author = (pr.get("user") or {}).get("login") if pr.get("author_association") in TRUSTED else None
    writes = cache(partial(can_write, api, root))

    def handled(thread, first, replies):
        resolver = (thread["resolvedBy"] or {}).get("login")
        if thread["isResolved"] and resolver and (resolver == author or writes(resolver)):
            return True
        if any(r["authorAssociation"] in TRUSTED and DISMISSED.search(r["body"] or "") for r in replies):
            return True
        return any(writes(r["user"]["login"]) for r in first["reactions"]["nodes"] if r["user"])

    try:
        if not any((c.get("user") or {}).get("login") == os.environ["BOT_LOGIN"] for c in pages(api, path + "/comments")):
            return []
        found = []
        for thread in review_threads(api, root.removeprefix("/repos/"), number):
            first = next(iter(thread["finding"]["nodes"]), None)
            writer = (first or {}).get("author") or {}
            if (writer.get("login"), writer.get("__typename")) != (bot, "Bot"):
                continue
            if not handled(thread, first, thread["replies"]["nodes"]):
                found.append(posted(thread["path"], thread["line"], first["body"]))
        return found
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        print(path, "open findings unknown", type(error).__name__, flush=True)
        return None
