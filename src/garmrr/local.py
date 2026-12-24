"""Try garmrr from this machine: review a pull request or a local diff, or send an event to a running edge."""

import hashlib
import hmac
import json
import os
import re
import subprocess
import tempfile
import uuid

import httpx

from garmrr import agent
from garmrr.adapters.github.auth import app_token, client, installation_client
from garmrr.adapters.github.pull_request import PullRequest
from garmrr.adapters.tracing import span
from garmrr.models.job import Job
from garmrr.repositories.database import connect
from garmrr.repositories.reviews import Reviews
from garmrr.services import pull_request
from garmrr.services.batches import select
from garmrr.settings import Settings

LINK = re.compile(r"(?:https://github\.com/)?([\w.-]+/[\w.-]+)(?:/pull/|#)([1-9]\d*)(?:[/?#].*)?")


def find(link):
    """Return (installation, repository, number) for a pull request link or owner/name#7."""
    match = LINK.fullmatch(link)
    if not match:
        raise SystemExit("Use a link such as https://github.com/owner/name/pull/7")
    with client(app_token()) as app:
        response = app.get(f"/repos/{match[1]}/installation")
    if response.status_code == 404:
        raise SystemExit(f"The GitHub App is not installed on {match[1]}")
    return response.raise_for_status().json()["id"], match[1], int(match[2])


def head(installation, repo, number):
    """The commit to review. Stops here if the pull request is closed, before any model call."""
    with installation_client(installation) as api:
        pr = PullRequest(api, repo, number).fetch()
    if pr["state"] != "open":
        raise SystemExit(f"{repo}#{number} is closed")
    return pr["head"]["sha"]


async def review(link, publish=False, sandbox=None, model=None):
    """Run one review here with no server, queue or webhook. Return its report, or None if there was no review."""
    installation, repo, number = find(link)
    head(installation, repo, number)
    os.environ.update(INSTALLATION_ID=str(installation), PUBLISH=str(publish).lower(), REPO_TOOLS="true")
    if sandbox:
        os.environ["EXECUTION_BACKEND"] = sandbox
    if model:
        os.environ.update(REVIEW_MODEL=model, REVIEW_MODEL_REVIEW=model)
    if os.getenv("EXECUTION_BACKEND") == "sprites" and not os.getenv("SPRITES_TOKEN"):
        raise SystemExit("Set SPRITES_TOKEN to use Fly Sprites")
    # Start with no history, so the same commit can be tried again.
    with tempfile.TemporaryDirectory(prefix="garmrr-") as folder:
        os.environ.update(STATE_DB=folder + "/reviews.db", SNAPSHOT_ROOT=folder + "/snapshots")
        with connect() as db:
            await pull_request.handle(db, Job(installation, repo, number, "review"))
            runs = Reviews(db).finished_runs()
    return json.loads(runs[-1][-1]) if runs else None


def send(link, url):
    """Sign the event GitHub would send for this pull request and post it to a local edge."""
    installation, repo, number = find(link)
    body = json.dumps({
        "action": "opened", "installation": {"id": installation}, "repository": {"full_name": repo},
        "pull_request": {"number": number, "head": {"sha": head(installation, repo, number)}},
    }).encode()
    signature = hmac.new(os.environ["WEBHOOK_SECRET"].encode(), body, hashlib.sha256).hexdigest()
    delivery = "local-" + uuid.uuid4().hex
    try:
        status = httpx.post(url, content=body, timeout=10, headers={
            "Content-Type": "application/json", "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": delivery, "X-Hub-Signature-256": "sha256=" + signature}).status_code
    except httpx.TransportError:
        raise SystemExit(f"Nothing is listening on {url}. Run: docker compose up -d --build --wait edge garmrr") from None
    if status != 202:
        raise SystemExit(f"The edge answered {status}" + (". Check WEBHOOK_SECRET" if status == 401 else ""))
    return delivery


async def review_diff(base):
    """Review tracked changes since base from their patches alone. Nothing is posted."""

    def git(*args):
        return subprocess.check_output(["git", *args])

    ref = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
    names = git("diff", "--name-only", "--no-renames", "-z", ref, "--").decode().split("\0")
    files = []
    for path in filter(None, names):
        patch = git(
            "--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--no-renames", ref, "--", path
        ).decode(errors="replace")
        i = patch.find("\n@@ ")
        files.append({"filename": path, "patch": patch[i + 1 :] if i >= 0 else ""})
    batches, skipped, _ = select(files, {})
    with span("garmrr.local_review", "chain"):
        results = [
            await agent.review(Settings.load().model, {"title": "Local diff against " + ref}, batch)
            for batch in batches
        ]
    return {"reports": results, "skipped": skipped}
