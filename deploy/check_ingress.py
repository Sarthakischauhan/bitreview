"""Check the operator's Fly origin with a harmless ping before changing GitHub settings."""

import hashlib
import hmac
import os
import re
import secrets

import httpx
from dotenv import dotenv_values


def check(client, secret):
    body = b'{"zen":"garmrr-' + secrets.token_hex(16).encode() + b'"}'
    headers = {"X-GitHub-Event": "ping", "Content-Type": "application/json"}
    signed = dict(headers)
    signed["X-Hub-Signature-256"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    def expect(response, code):
        if response.status_code != code:
            raise SystemExit(f"STOP: {response.request.url.path} expected {code}, got {response.status_code}")

    expect(client.get("/readyz"), 200)
    expect(client.post("/webhook", headers=headers, content=body), 401)
    expect(client.post("/webhook", headers=signed, content=body + b" "), 401)
    expect(client.post("/webhook", headers=signed, content=body), 202)
    for path in ("/review", "/answer", "/runs"):
        expect(client.post(path, json={}), 404)
    print("Passed: ready, unsigned and altered pings rejected, signed ping accepted, reviewer routes absent.")


if __name__ == "__main__":
    app = os.environ["APP"]
    secret = dotenv_values(".env", interpolate=False).get("WEBHOOK_SECRET")
    if not secret or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", app):
        raise SystemExit("Check APP and WEBHOOK_SECRET")
    with httpx.Client(base_url=f"https://{app}.fly.dev", timeout=10, follow_redirects=False) as client:
        check(client, secret)
