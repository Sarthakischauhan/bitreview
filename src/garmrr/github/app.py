"""GitHub App authentication and paginated REST reads; the only module that reads the app key."""

import os
import time
from pathlib import Path

import httpx
import jwt


def app_token():
    now = int(time.time())
    key = os.getenv("APP_PRIVATE_KEY") or Path(os.getenv("APP_PRIVATE_KEY_PATH", "/run/app.pem")).read_text()
    return jwt.encode(
        dict(iat=now - 60, exp=now + 540, iss=os.environ["APP_ID"]),
        key,
        algorithm="RS256",
    )


def client(token, transport=None):
    return httpx.Client(
        base_url=os.getenv("GITHUB_API_URL", "https://api.github.com"),
        headers={"Authorization": "Bearer " + token},
        timeout=30,
        transport=transport,
    )


def allowed(installation):
    ids = os.getenv("INSTALLATION_ID", "").split(",")
    allow = {int(i) for i in ids if i.strip()}
    return not allow or installation in allow


def pages(api, path, field=None):
    page = 1
    while True:
        response = api.get(
            path, params=dict(per_page=100, page=page)
        ).raise_for_status()
        data = response.json()
        yield from data[field] if field else data
        if "next" not in response.links:
            break
        page += 1


def installation_client(installation, transport=None):
    with client(app_token(), transport) as app:
        response = app.post(f"/app/installations/{installation}/access_tokens")
        token = response.raise_for_status().json()["token"]
    return client(token, transport)
