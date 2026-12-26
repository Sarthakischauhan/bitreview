"""Tell the pull request when garmrr has given up on a job."""

from garmrr.adapters.github.auth import installation_client
from garmrr.adapters.github.pull_request import PullRequest, mine
from garmrr.models import presentation
from garmrr.settings import Settings


def report(job, delivery, sha, reason, transport=None):
    """Post one comment for this delivery, unless nobody is waiting for the result any more."""
    installation, repo, number, kind = job
    if not Settings.load().publish or kind == "recount":  # The next review counts again.
        return
    marker = f"<!-- garmrr-failed:{delivery} -->"
    with installation_client(installation, transport) as api:
        pull = PullRequest(api, repo, number)
        pr = pull.fetch()
        if pr["state"] != "open" or pr["draft"] or (sha and sha != pr["head"]["sha"]):
            return
        # The queue can deliver twice, so GitHub decides whether this was already said.
        if any(marker in (c.get("body") or "") for c in mine(pull.conversation())):
            return
        pull.comment(f"{marker}\n{presentation.failure(kind, reason)}")
    print(pull.path, "failure reported", flush=True)
