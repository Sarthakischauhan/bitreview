"""Client for the Cloudflare Worker: the lease its Durable Object holds for a pull request, and its webhook."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from contextvars import ContextVar
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)
active = ContextVar("review_lease", default=None)
# The coordinator grants 90 seconds. Stop retrying early enough that no other run can own the PR.
LEASE = 90
MARGIN = 15
RETRY = 3


def trusted(url):
    """HTTPS, or plain HTTP to a bare name such as edge, as between containers."""
    parts = urlsplit(url)
    return parts.scheme == "https" or bool(parts.scheme == "http" and re.fullmatch(r"[a-z][a-z0-9_-]*", parts.hostname or ""))


def transient(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return isinstance(exc, httpx.TransportError)


class Lease:
    def __init__(self, job, delivery, sha):
        installation, repo, number, _ = job
        self.sha = sha
        self.current = None
        self.until = 0
        self.reason = None  # Why the job failed. Sent with a release, returned once no attempts are left.
        self.fields = dict(scope=f"{installation}:{repo.lower()}:{number}",
                           delivery=delivery, owner=uuid.uuid4().hex)

    async def send(self, action):
        started = time.monotonic()
        url = os.environ["COORDINATOR_URL"].rstrip("/")
        if not trusted(url):
            raise ValueError("HTTPS coordinator required")
        data = json.dumps(dict(self.fields, reason=self.reason, timestamp=int(time.time()), action=action)).encode()
        sig = hmac.new(os.environ["QUEUE_SECRET"].encode(), b"lease:" + data, hashlib.sha256)
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            response = await client.post(url + "/lease", content=data, headers={"X-Garmrr-Lease": sig.hexdigest()})
        result = response.raise_for_status().json()
        if result["state"] == "claimed":
            self.fields["generation"] = result["generation"]
        if result["state"] == "failed":
            self.reason = result.get("reason")
        if result["state"] in ("claimed", "renewed"):
            self.until = started + LEASE - MARGIN
        return result["state"]

    async def release(self, reason=None):
        """Give the pull request back. If this fails, the lease simply runs out."""
        self.reason = reason
        try:
            await self.send("release")
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("Lease release failed, waiting for expiry")

    async def confirm(self, action):
        """Ride out coordinator blips while the last confirmed lease still protects this run."""
        while True:
            try:
                return await self.send(action)
            except httpx.HTTPError as exc:
                if not transient(exc) or time.monotonic() + RETRY >= self.until:
                    raise
                log.warning("Lease %s retrying after %s", action, type(exc).__name__)
            await asyncio.sleep(RETRY)

    async def check(self):
        if await self.confirm("renew") != "renewed":
            raise RuntimeError("Review lease lost")


def send_event(url, event, delivery):
    """Post a pull request event to a Worker, signed as GitHub would. Return the status, or None if nothing listens."""
    body = json.dumps(event).encode()
    signature = hmac.new(os.environ["WEBHOOK_SECRET"].encode(), body, hashlib.sha256).hexdigest()
    try:
        return httpx.post(url, content=body, timeout=10, headers={
            "Content-Type": "application/json", "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": delivery, "X-Hub-Signature-256": "sha256=" + signature}).status_code
    except httpx.TransportError:
        return None


async def guard():
    if lease := active.get():
        await lease.check()
