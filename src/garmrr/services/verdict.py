"""Whether a pull request looks safe to merge. Fixed rules decide, the model only supplies findings.

GitHub keeps a bot's approval or block until the bot replaces or dismisses it, so old ones are withdrawn here.
"""

import os
import re

import httpx

from garmrr.adapters.github.auth import pages
from garmrr.services.commands import TRUSTED
from garmrr.services.feedback import DISMISSED
from garmrr.services.presentation import severity

# Left in a review that covered every changed file, so an incremental review can build on it.
COMPLETE = "<!-- garmrr-complete -->"
EVENTS = {"safe": ("approve", "APPROVE"), "block": ("block", "REQUEST_CHANGES")}
THREADS = """query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: 50, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { isResolved resolvedBy { login }
        finding: comments(first: 1) { nodes {
          author { login __typename } body
          reactions(content: THUMBS_DOWN, first: 50) { nodes { user { login } } }
        } }
        replies: comments(last: 100) { nodes { authorAssociation body } }
      }
    }
  } }
}"""


def threads(api, repo, number):
    owner, name = repo.split("/")
    after = None
    while True:
        variables = dict(owner=owner, name=name, number=int(number), after=after)
        response = api.post("/graphql", json={"query": THREADS, "variables": variables}).raise_for_status().json()
        if response.get("errors"):
            raise ValueError("GraphQL error")
        page = response["data"]["repository"]["pullRequest"]["reviewThreads"]
        yield from page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def still_open(api, path, pr):
    """Severities of earlier findings nobody has dealt with, or None if GitHub could not say.

    Anyone can react on a public repository and authors can resolve threads on their own pull request,
    so only people who can write to the repository count.
    """
    root, number = path.rsplit("/pulls/", 1)
    bot = os.environ["BOT_LOGIN"].removesuffix("[bot]")
    author = (pr.get("user") or {}).get("login") if pr.get("author_association") in TRUSTED else None
    writers = {}

    def writes(login):
        if login not in writers:
            response = api.get(f"{root}/collaborators/{login}/permission")
            writers[login] = response.is_success and response.json().get("permission") in ("admin", "write")
        return writers[login]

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
        for thread in threads(api, root.removeprefix("/repos/"), number):
            first = next(iter(thread["finding"]["nodes"]), None)
            writer = (first or {}).get("author") or {}
            if (writer.get("login"), writer.get("__typename")) != (bot, "Bot"):
                continue
            if not handled(thread, first, thread["replies"]["nodes"]):
                found.append(severity(first["body"]))
        return found
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        print(path, "open findings unknown", type(error).__name__, flush=True)
        return None


def decide(severities, complete):
    """severities is None when earlier findings could not be read, and holds None for an unknown severity."""
    if "high" in (severities or ()):
        return "block"
    if severities is None or None in severities or not (complete or severities):
        return "unsure"
    return "call" if severities else "safe"


def event(verdict, config, pr):
    """The kind of GitHub review to post. Approving or blocking is off until .garmrr.json turns it on."""
    setting, name = EVENTS.get(verdict, (None, "COMMENT"))
    if not config.get(setting) or (name == "APPROVE" and pr.get("author_association") not in TRUSTED):
        return "COMMENT"
    return name


def completed(bodies):
    """Commits whose review covered the whole pull request."""
    return {m[1] for body in bodies if COMPLETE in body and (m := re.search(r"<!-- garmrr:([0-9a-f]+):", body))}


def post(api, path, review, old):
    """Post a review. An approval or block replaces the old ones, a comment does not, so they go first.

    GitHub refuses some approvals, such as on the app's own pull request. The findings still matter.
    """
    if review["event"] == "COMMENT":
        withdraw(api, path, old, "Replaced by a newer review.")
    response = api.post(path + "/reviews", json=review)
    if response.status_code == 422 and review["event"] != "COMMENT":
        print(path, "GitHub refused", review["event"], "so posting a comment instead", flush=True)
        return post(api, path, dict(review, event="COMMENT"), old)
    response.raise_for_status()
    return review["event"]


def withdraw(api, path, reviews, reason):
    """Dismiss garmrr's own earlier approvals and blocks.

    A block that stays is only a nuisance. An approval that stays is not safe, so fail and let the job retry.
    """
    for review in reviews:
        try:
            api.put(f"{path}/reviews/{review['id']}/dismissals", json={"message": reason}).raise_for_status()
        except httpx.HTTPError as error:
            print(path, "could not withdraw", review["state"], type(error).__name__, flush=True)
            if review["state"] == "APPROVED":
                raise


def apply_labels(api, path, names):
    """Add labels last. A review that is already posted must not fail over them."""
    root, number = path.rsplit("/pulls/", 1)
    try:
        api.post(f"{root}/issues/{number}/labels", json={"labels": names}).raise_for_status()
        return names
    except httpx.HTTPError as error:
        print(path, "labels not added", type(error).__name__, flush=True)
        return []
