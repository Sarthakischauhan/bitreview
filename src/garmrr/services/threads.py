"""Answer replies to garmrr's review comments."""

import os
import re

import httpx

from garmrr import agent
from garmrr.adapters import tracing
from garmrr.adapters.coordinator import guard
from garmrr.adapters.github.content import read
from garmrr.adapters.symphony import OutOfQuota
from garmrr.models.text import reason, redact
from garmrr.models.commands import DISMISS, TRUSTED, is_command
from garmrr.models.presentation import plain
from garmrr.settings import Settings

FALLBACK = "I couldn't produce a safe answer for this thread."


def current_code(api, root, sha, comment):
    """The commented part of the file as it is now. The comment itself only carries the diff from back then."""
    try:
        text = read(api, root, sha, comment["path"])
    except httpx.HTTPError as error:  # The diff alone can still answer most questions.
        print(root, "current code unavailable", type(error).__name__, flush=True)
        return None
    if text is None:
        return None
    start = max(0, (comment.get("line") or comment.get("original_line") or 1) - 61)
    rows = text.splitlines()[start:start + 120]
    return "\n".join(f"{n} {row}" for n, row in enumerate(rows, start + 1))[:8000]


async def ask(payload):
    return await agent.answer(Settings.load().model, payload)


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
            and not is_command(last["body"])
        ):
            yield root, thread


async def answer(api, store, path, pr, publish, comments):
    if pr["draft"] or pr.get("state", "open") != "open":
        return
    bot = os.environ["BOT_LOGIN"]
    done = 0
    for root, thread in pending(comments, bot):
        last = thread[-1]
        if done == 3:
            break
        if store.is_answered(last["id"]):
            continue
        done += 1
        try:
            with tracing.span("garmrr.reply", "chain", **tracing.pull_request(path, pr, publish)) as observation:
                tracing.annotate(observation, input=last.get("body"))
                messages = [root, *thread[1:][-7:]]
                result = await ask(
                    dict(
                        question=(last.get("body") or "")[:2000],
                        thread=[
                            dict(
                                role="reviewer" if m is root else "user",
                                body=plain(m.get("body"))[:2000],
                            )
                            for m in messages
                        ],
                        path=root.get("path"),
                        diff_hunk=(root.get("diff_hunk") or "")[:4000],
                        current_code=current_code(api, path.rsplit("/pulls/", 1)[0], pr["head"]["sha"], root),
                        title=pr["title"],
                    )
                )
                text = result.get("answer")
                if not isinstance(text, str) or not text.strip():
                    text = FALLBACK
                text = redact(text)
                if re.search(r"@|://|www\.|[<>]", text, re.I):
                    text = FALLBACK
                tracing.annotate(observation, output=text)
                if publish:
                    await guard()
                    api.post(
                        f"{path}/comments/{root['id']}/replies", json={"body": text.strip()}
                    ).raise_for_status()
                store.mark_answered(last["id"])
                print(path, "answered", last["id"], "live" if publish else "dry run", flush=True)
        except OutOfQuota:
            raise
        except Exception as error:
            print(path, "thread", root["id"], reason(error), flush=True)
