"""Reach the private reviewer over HTTP, or in process when the host mounted it."""

import os

import httpx

from garmrr.settings import embedded, policy

mounted = None


def mount(app):
    global mounted
    mounted = app


def connect_agent():
    if embedded():
        if mounted is None:
            raise RuntimeError("Reviewer is not mounted")
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mounted), base_url="http://review.internal", trust_env=False
        )
    return httpx.AsyncClient(
        base_url=os.getenv("AGENT_URL", "http://agent:8000"),
        timeout=httpx.Timeout(30, read=policy().agent_read_timeout),
        trust_env=True,
    )
