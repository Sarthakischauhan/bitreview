"""Check who sent an event and turn it into a job."""

import hashlib
import hmac

from garmrr.services.commands import COMMANDS, TRUSTED

ACTIONS = {"opened", "reopened", "synchronize", "ready_for_review"}


def signed(secret, body, signature):
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + digest, signature or "")


def route(event, payload):
    installation = (payload.get("installation") or {}).get("id")
    repo = (payload.get("repository") or {}).get("full_name")
    action = payload.get("action")
    comment = payload.get("comment") or {}
    human = (comment.get("user") or {}).get("type") != "Bot"
    if not installation or not repo:
        return None
    if event == "pull_request" and action in ACTIONS:
        return installation, repo, payload["pull_request"]["number"], "review"
    if (
        event == "issue_comment"
        and action == "created"
        and human
        and "pull_request" in (payload.get("issue") or {})
        and comment.get("author_association") in TRUSTED
        and (comment.get("body") or "").strip().startswith(COMMANDS)
    ):
        return installation, repo, payload["issue"]["number"], "review"
    if (
        event == "pull_request_review_comment"
        and action == "created"
        and human
        and comment.get("in_reply_to_id")
    ):
        return installation, repo, payload["pull_request"]["number"], "chat"
    return None
