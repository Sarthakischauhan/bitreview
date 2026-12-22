"""Local webhook smoke test. No GitHub account or model key required."""

import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
SHA = "a" * 40
PR = "/repos/demo/shop/pulls/7"
URL = "http://127.0.0.1:8787/webhook"


def github(request):
    path = request.url.path
    if request.method == "POST" and path == PR + "/reviews":
        Path(os.environ["CAPTURE"]).write_bytes(request.content)
        return httpx.Response(201, json={})
    if path == PR:
        return httpx.Response(
            200,
            json={
                "title": "Simplify average",
                "state": "open",
                "draft": False,
                "head": {"sha": SHA},
                "base": {"sha": "b" * 40},
                "changed_files": 1,
            },
        )
    if path == PR + "/files":
        return httpx.Response(
            200,
            json=[
                {
                    "filename": "stats.py",
                    "patch": "@@ -1,2 +1,2 @@\n def mean(xs):\n-    return sum(xs)/len(xs) if xs else 0\n+    return sum(xs)/len(xs)",
                }
            ],
        )
    if path.endswith(("/comments", "/reviews")):
        return httpx.Response(200, json=[])
    return httpx.Response(404)


async def model(name, system, data, tools, limits, **runtime):
    assert data["title"] == "Simplify average"
    report = next(tool for tool in tools if tool.name == "report")
    answer = await report.execute(sink=None, args={
        "path": "stats.py", "line": 2, "severity": "high",
        "title": "Averaging an empty list now crashes",
        "explanation": "mean([]) used to return 0. It now raises ZeroDivisionError.",
        "fix": "Restore the empty-list guard.",
        "evidence": [{"path": "stats.py", "revision": "head", "line": 2, "code": "return sum(xs)/len(xs)"}],
    })
    assert answer == "accepted", answer
    return {"output_text": "Removed the empty-list guard in mean."}


def serve(role):
    import uvicorn

    if role == "agent":
        from garmrr.adapters import symphony
        from garmrr.api import agent as service

        symphony.live = model
        uvicorn.run(service.app, host="127.0.0.1", port=8000)
    else:
        from garmrr.api import webhook
        from garmrr.services import pull_request

        pull_request.installation_client = lambda *args: httpx.Client(
            base_url="https://github.invalid", transport=httpx.MockTransport(github)
        )
        uvicorn.run(webhook.app, host="127.0.0.1", port=8080)


def wait_for(client, url, expected, process):
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError(f"Failed to start {url}")
        try:
            if client.get(url).status_code == expected:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise TimeoutError(url)


def stop(p):
    p.terminate()
    try:
        p.wait(timeout=4)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()


def run(real=False):
    with (
        tempfile.TemporaryDirectory() as folder,
        ExitStack() as stack,
        httpx.Client(trust_env=False) as client,
    ):
        root = HERE.parent
        settings = {}
        secret = secrets.token_hex(32)
        if real:
            from dotenv import dotenv_values

            settings = {k: v for k, v in dotenv_values(root / ".env", interpolate=False).items() if v}
            secret = settings.get("WEBHOOK_SECRET", "")
            if not settings.get("APP_ID") or len(secret) < 20 or not settings.get("BOT_LOGIN"):
                raise SystemExit("Set APP_ID, BOT_LOGIN and a random WEBHOOK_SECRET in .env")
            if not (root / "app.pem").is_file() or not any(k.endswith("_API_KEY") for k in settings):
                raise SystemExit("Supply app.pem and a model API key in .env")
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "SYSTEMROOT") if k in os.environ}
        env.update(
            PYTHONPATH=str(HERE.parent / "src"),
            CI="true",
        )
        capture = Path(folder) / "review.json"
        for name in ("local.capnp", "worker.mjs"):
            (Path(folder) / name).write_bytes((HERE / name).read_bytes())
        (Path(folder) / "secret.txt").write_text(secret)
        children = []
        for role, url in [
            ("agent", "http://127.0.0.1:8000/openapi.json"),
            ("backend", "http://127.0.0.1:8080/healthz"),
        ]:
            local = dict(env, SNAPSHOT_ROOT=folder + "/snapshots")
            if settings.get("GARMRR_RUN_CONFIG"):
                local["GARMRR_RUN_CONFIG"] = str((root / settings["GARMRR_RUN_CONFIG"]).resolve())
            if role == "backend":
                local.update(
                    AGENT_URL="http://127.0.0.1:8000",
                    WEBHOOK_SECRET=secret,
                    STATE_DB=folder + "/demo.sqlite3",
                    CAPTURE=str(capture),
                    BOT_LOGIN="demo[bot]",
                    PUBLISH="true",
                )
            args = [sys.executable, __file__, role]
            if real:
                if role == "backend":
                    local.update(
                        APP_PRIVATE_KEY_PATH=str(root / "app.pem"),
                        STATE_DB=str(root / "reviews.sqlite3"),
                        PUBLISH=settings.get("PUBLISH", "false"),
                        BOT_LOGIN=settings["BOT_LOGIN"],
                        APP_ID=settings["APP_ID"],
                        INSTALLATION_ID=settings.get("INSTALLATION_ID", ""),
                        REPO_TOOLS=settings.get("REPO_TOOLS", "false"),
                    )
                    local["REVIEW_WORKERS"] = settings.get("REVIEW_WORKERS", "2")
                    module = "garmrr.api.webhook:app"
                else:
                    local.update(
                        {k: v for k, v in settings.items() if k.endswith("_API_KEY") or k == "REVIEW_MODEL"}
                    )
                    allowed = {
                        "SESSION_DIR",
                        "EXECUTION_BACKEND",
                        "SPRITES_TOKEN",
                        "GARMRR_RUN_TOKEN",
                        "LANGFUSE_PUBLIC_KEY",
                        "LANGFUSE_SECRET_KEY",
                        "LANGFUSE_BASE_URL",
                    }
                    local.update(
                        {k: v for k, v in settings.items() if k in allowed or k.startswith("REVIEW_MODEL_")}
                    )
                    module = "garmrr.api.agent:app"
                args = [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    module,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8000" if role == "agent" else "8080",
                ]
            p = subprocess.Popen(args, env=local)
            children.append(p)
            stack.callback(stop, p)
            wait_for(client, url, 200, p)
        p = subprocess.Popen(
            [HERE / "node_modules/.bin/workerd", "serve", "local.capnp"],
            cwd=folder,
            env=env,
        )
        stack.callback(stop, p)
        children.append(p)
        wait_for(client, URL, 405, p)
        if real:
            print(
                "Ready at",
                URL,
                "Publishing:",
                settings.get("PUBLISH") == "true",
                flush=True,
            )
            while True:
                time.sleep(1)
                if any(proc.poll() is not None for proc in children):
                    raise RuntimeError("Local service exited")
        body = json.dumps(
            {
                "action": "opened",
                "installation": {"id": 1},
                "repository": {"full_name": "demo/shop"},
                "pull_request": {"number": 7, "head": {"sha": SHA}},
            }
        ).encode()
        headers = {
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "local-7",
            "X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
        }
        assert client.post(URL, content=body + b" ", headers=headers).status_code == 401
        response = client.post(URL, content=body, headers=headers)
        assert response.status_code == 202, response.status_code
        for _ in range(100):
            if capture.exists():
                result = json.loads(capture.read_text())
                assert result["commit_id"] == SHA and result["event"] == "COMMENT"
                assert result["comments"][0]["line"] == 2
                print(
                    "Captured mock GitHub review",
                    json.dumps(result, indent=2),
                    flush=True,
                )
                return
            time.sleep(0.1)
        raise TimeoutError("No review received")


if __name__ == "__main__":
    if sys.argv[1:] in (["agent"], ["backend"]):
        serve(sys.argv[1])
    elif sys.argv[1:] in ([], ["--real"]):
        try:
            run(real=bool(sys.argv[1:]))
        except KeyboardInterrupt:
            pass
    else:
        raise SystemExit("Usage: python edge/local.py [--real]")
