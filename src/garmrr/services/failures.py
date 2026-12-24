"""Tell the pull request when garmrr has given up on a job."""

import os

from garmrr.adapters.github.auth import installation_client, pages
from garmrr.models import presentation


def report(job, delivery, sha, reason, transport=None):
    """Post one comment for this delivery, unless nobody is waiting for the result any more."""
    installation, repo, number, kind = job
    if os.getenv("PUBLISH") != "true":
        return
    thread, marker = f"/repos/{repo}/issues/{number}/comments", f"<!-- garmrr-failed:{delivery} -->"
    with installation_client(installation, transport) as api:
        pr = api.get(f"/repos/{repo}/pulls/{number}").raise_for_status().json()
        if pr["state"] != "open" or pr["draft"] or (sha and sha != pr["head"]["sha"]):
            return
        # The queue can deliver twice, so GitHub decides whether this was already said.
        bot = os.environ["BOT_LOGIN"]
        if any(marker in (c.get("body") or "") for c in pages(api, thread) if (c.get("user") or {}).get("login") == bot):
            return
        body = f"{marker}\n{presentation.failure(kind, reason)}"
        api.post(thread, json={"body": body}).raise_for_status()
    print(f"/repos/{repo}/pulls/{number}", "failure reported", flush=True)
