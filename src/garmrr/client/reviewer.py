"""Keep the reviewer API private, with an optional in-process ASGI transport."""

import os

import httpx

from garmrr.settings import embedded, policy


def reviewer_client():
    if embedded():
        from garmrr.service.reviewer import app

        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://review.internal", trust_env=False
        )
    return httpx.AsyncClient(
        base_url=os.getenv("AGENT_URL", "http://agent:8000"),
        timeout=httpx.Timeout(30, read=policy().agent_read_timeout),
        trust_env=True,
    )
