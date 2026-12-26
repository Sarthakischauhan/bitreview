"""Read how people responded to earlier findings: what they rejected and what is still open."""

import re
from functools import cache

from garmrr.adapters.github.auth import GitHubError
from garmrr.adapters.github.pull_request import mine
from garmrr.models.commands import DISMISS, TRUSTED
from garmrr.models.diff import squash
from garmrr.models.presentation import FIXED, WITHDRAWN, plain, posted

DISMISSED = re.compile("|".join(map(re.escape, DISMISS)), re.I)
REJECT = {"-1", "confused"}
ACCEPT = {"+1", "heart", "hooray"}


def learn(pull, store):
    """Record how the team judged garmrr's findings. Return the ones already posted and recently rejected ones."""
    comments, ours, verdicts = [], {}, {}
    try:
        comments = pull.diff_comments()
        ours = {c["id"]: c for c in mine(comments) if not c.get("in_reply_to_id")}
        for c in comments:
            if (c.get("in_reply_to_id") in ours and c.get("author_association") in TRUSTED
                    and DISMISSED.search(c.get("body") or "")):
                verdicts[c["in_reply_to_id"]] = "rejected"
            elif c.get("in_reply_to_id") in ours and mine([c]) and WITHDRAWN in (c.get("body") or ""):
                verdicts[c["in_reply_to_id"]] = "rejected"
        for id in ours.keys() - verdicts.keys():
            if verdict := judged(pull.reactions(ours[id])):
                verdicts[id] = verdict
    except GitHubError as error:
        print(pull.path, "feedback", type(error).__name__, flush=True)
    store.save_feedback(pull.repo, [
        (id, ours[id].get("path"), claim(ours[id].get("body")), verdict) for id, verdict in verdicts.items()
    ])
    counts = store.feedback_counts(pull.repo)
    print(pull.path, "feedback", counts.get("accepted", 0), "accepted", counts.get("rejected", 0), "rejected", flush=True)
    prior = [
        dict(path=c["path"], line=c.get("line"), body=plain(c["body"])[:500]) for c in findings(comments)
        if (c.get("line") or c.get("subject_type") == "file") and c.get("body")
    ]
    return prior, store.rejected(pull.repo)


def findings(comments):
    """garmrr's findings, without the fixed ones. A bug that comes back has to be reported again."""
    ours = mine(comments)
    fixed = {c.get("in_reply_to_id") for c in ours if FIXED in (c.get("body") or "")}
    return [c for c in ours if not c.get("in_reply_to_id") and c["id"] not in fixed]


def judged(reactions):
    """The verdict of everyone but garmrr. One rejection outweighs any praise."""
    reactions = list(reactions)
    own = mine(reactions)
    given = {r.get("content") for r in reactions if r not in own}
    return "rejected" if given & REJECT else "accepted" if given & ACCEPT else None


def claim(body):
    """What a finding says, without its suggested code."""
    return re.sub(r"```suggestion\n.*?```", "", plain(body), flags=re.S).strip()[:400]


def still_open(pull, pr):
    """Earlier findings nobody has dealt with, or None if GitHub could not say.

    Anyone can react on a public repository and authors can resolve threads on their own pull request,
    so only people who can write to the repository count.
    """
    author = (pr.get("user") or {}).get("login") if pr.get("author_association") in TRUSTED else None
    writes = cache(pull.can_write)

    def handled(thread, first):
        resolver = (thread["resolvedBy"] or {}).get("login")
        if thread["isResolved"] and resolver and (resolver == author or writes(resolver)):
            return True
        replies = thread["replies"]["nodes"]
        if any(marker in (r["body"] or "") for marker in (FIXED, WITHDRAWN) for r in replies if wrote(r)):
            return True
        if any(r["authorAssociation"] in TRUSTED and DISMISSED.search(r["body"] or "") for r in replies):
            return True
        return any(writes(r["user"]["login"]) for r in first["reactions"]["nodes"] if r["user"])

    try:
        if not mine(pull.diff_comments()):
            return []
        firsts = ((thread, next(iter(thread["finding"]["nodes"]), None)) for thread in pull.threads())
        return [dict(posted(thread["path"], thread["line"], first["body"]), thread=thread["id"], comment=first["databaseId"],
                     commit=(first["originalCommit"] or {}).get("oid"), replies=said(thread, first),
                     # The hunk ends with the line that the finding is about.
                     code=squash((first.get("diffHunk") or "").rpartition("\n")[2][1:])) for thread, first in firsts
                if first and wrote(first) and not handled(thread, first)]
    except (GitHubError, ValueError, KeyError, TypeError) as error:
        print(pull.path, "open findings unknown", type(error).__name__, flush=True)
        return None


def said(thread, first):
    """What garmrr and the team wrote below a finding, newest last."""
    return [dict(role="reviewer" if wrote(r) else "team", body=plain(r["body"])[:2000]) for r in thread["replies"]["nodes"]
            if r["body"] != first["body"] and (wrote(r) or r["authorAssociation"] in TRUSTED)][-6:]


def wrote(comment):
    """GraphQL names a bot without the [bot] suffix that REST uses."""
    author = comment.get("author") or {}
    return author.get("__typename") == "Bot" and bool(mine([{"user": {"login": f"{author.get('login')}[bot]"}}]))
