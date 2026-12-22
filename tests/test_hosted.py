import asyncio
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from garmrr.client.sandbox import workspace
from garmrr.harness.tools import repository
from garmrr.harness.tools.proxy import Proxy
from garmrr.harness.tools.verification import verification_tools
from garmrr.jobs import hosted
from garmrr.harness import investigation, orchestrator
from garmrr.review.findings import publishable, summarize
from garmrr.review.secrets import redact
from garmrr.settings import policy


class Hosted(unittest.IsolatedAsyncioTestCase):
    before = staticmethod(lambda lease: None)

    async def test_claim_and_guard(self):
        tasks = set()
        job = (1, "org/repo", 2, "review")
        msg = dict(delivery="abc", event="issue_comment")
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, STATE_DB=root+"/db", REVIEW_WORKERS="1"):
            calls = []

            async def send(lease, action):
                calls.append(action)
                return {"claim":"claimed", "renew":"renewed", "finish":"done"}[action]

            async def handle(db, payload):
                self.assertEqual(payload, job)
                await hosted.guard()

            with patch.object(hosted.Lease, "send", send):
                self.assertEqual(await hosted.dispatch(tasks, job, msg, handle), "pending")
                self.assertEqual(await hosted.dispatch(tasks, job, msg, handle), "pending")
                await asyncio.gather(*tasks)
            self.assertEqual(calls, ["claim","renew","finish"])

    async def test_expired_lease_blocks_publication(self):
        lease = hosted.Lease((1, "a/b", 5, "review"), "x", None)
        lease.send = AsyncMock(return_value="lost")
        token = hosted.active.set(lease)
        try:
            with self.assertRaisesRegex(RuntimeError, "lease lost"):
                await hosted.guard()
        finally:
            hosted.active.reset(token)

    async def test_guest_tools_and_exclusions(self):
        # Exercise the bundled stdlib guest in a separate process on synthetic input only.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("runner.py", "extract.py"):
                code = Path(workspace.__file__).with_name(name).read_text()
                (root/name).write_text(code.replace("/tmp/", folder+"/").replace('Path("/tmp")', 'Path('+repr(folder)+')'))
            (root/"repository.py").write_bytes(Path(repository.__file__).read_bytes())
            (root/"history.json").write_text("[]")
            for rev in ("base","head"):
                with tarfile.open(root/(rev+".tar.gz"), "w:gz") as archive:
                    for path in ("test.py","private","../escape"):
                        entry = tarfile.TarInfo("repo/"+path)
                        entry.size = len(rev)
                        archive.addfile(entry, io.BytesIO(rev.encode()))
            guest = workspace.Workspace(None, 0, policy().sandbox)

            async def command(*args):
                return subprocess.check_output([sys.executable,"-I",str(root/"runner.py"),args[-1]], text=True)

            guest.command = command
            await guest.call("prepare", exclude=["private"])
            self.assertFalse((root/"review/head/private").exists())
            self.assertFalse((root/"review/escape").exists())
            proxy = Proxy(guest, 3, policy())
            tools = {tool.name:tool for tool in proxy.tools()}
            self.assertEqual(len(tools), 7)
            self.assertIn("head", await tools["read_file"].func(path="test.py"))
            self.assertIn("base", await tools["read_base_version"].func(path="test.py"))
            self.assertIn("test.py", proxy.reads)
            guest.bash = AsyncMock(return_value="ok")
            async with verification_tools(proxy) as available:
                self.assertEqual(await available[-1].func(command="pwd"), "ok")

    def test_ordinary_words_and_code_are_not_secrets(self):
        for text in ("the disk-snapshot-cleanup-v2 job never runs", "risk-assessment-service-2 drops errors",
                     "api_key=os.environ is read before load", "password = request.form is logged",
                     "access_token = get_token2() can be None", "password: required when SSO is off"):
            self.assertEqual(redact(text), text)

    def test_credentials_are_masked(self):
        # Assembled at runtime so secret scanners do not flag this file.
        for value in ("sk-" + "proj-a1B2c3D4e5F6g7H8i9J0", "gh" + "s_" + "a1B2" * 9, "AKIA" + "A1B2C3D4E5F6G7H8",
                      "-----BEGIN RSA " + "PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"):
            self.assertEqual(redact(f"Uses {value} here"), "Uses REDACTED here")
        self.assertEqual(redact("password = 'correcthorse'"), "password = 'REDACTED'")
        self.assertEqual(redact("DB_PASSWORD=hunter2hunter2"), "DB_PASSWORD=REDACTED")
        with patch.dict(os.environ, SPRITES_TOKEN="plain words no pattern", APP_PRIVATE_KEY_PATH="/run/app.pem"):
            self.assertEqual(redact("got plain words no pattern from /run/app.pem"), "got REDACTED from /run/app.pem")

    def test_finding_with_a_secret_is_masked_and_still_published(self):
        item = dict(path="a.py", line=1, severity="high", body="Hardcoded password = 'correcthorse' ships to clients",
                    suggestion="password = 'correcthorse'")
        suppressed = []
        comment, = publishable([item], {}, {("a.py", 1): 1}, {("a.py", None, 1)}, suppressed,
                               legacy_render=lambda c: c["body"])
        self.assertEqual(comment["body"], "Hardcoded password = 'REDACTED' ships to clients")
        self.assertEqual(comment["legacy_body"], comment["body"])
        self.assertEqual(suppressed, [])
        self.assertEqual(summarize("Adds password = 'correcthorse'"), "Adds password = 'REDACTED'")

    async def run_with_renewals(self, outcomes):
        """Run one review whose coordinator answers renewals with the given outcomes, then succeeds."""
        calls, outcomes, sleep = [], list(outcomes), asyncio.sleep
        renewed = asyncio.Event()

        async def post(client, url, content, headers):
            action = json.loads(content)["action"]
            calls.append(action)
            outcome = outcomes.pop(0) if action == "renew" and outcomes else 200
            if action == "renew" and outcome == 200:
                renewed.set()
            if isinstance(outcome, Exception):
                raise outcome
            state = {"claim": "claimed", "renew": "renewed", "finish": "done", "release": "released"}[action]
            return httpx.Response(outcome, json=dict(state=state, generation=1), request=httpx.Request("POST", url))

        async def handle(db, job):
            await asyncio.wait_for(renewed.wait(), 5)
            calls.append("reviewed")

        lease = hosted.Lease((1, "o/r", 2, "review"), "d", None)
        with tempfile.TemporaryDirectory() as root, \
                patch.dict(os.environ, STATE_DB=root + "/db", COORDINATOR_URL="https://c.invalid", QUEUE_SECRET="q"), \
                patch.object(httpx.AsyncClient, "post", post), \
                patch.object(hosted.asyncio, "sleep", lambda _: sleep(0.001)):
            await lease.send("claim")
            self.before(lease)
            await hosted.execute((1, "o/r", 2, "review"), lease, handle)
        return calls

    async def test_coordinator_blips_do_not_cancel_a_review(self):
        calls = await self.run_with_renewals([httpx.ReadTimeout("blip"), 503])
        self.assertIn("reviewed", calls)
        self.assertEqual(calls[-1], "finish")
        self.assertNotIn("release", calls)

    async def test_retries_stop_before_the_lease_can_be_reclaimed(self):
        self.before = lambda lease: setattr(lease, "until", 0)
        calls = await self.run_with_renewals([httpx.ReadTimeout("down")])
        self.assertEqual(calls, ["claim", "renew", "release"])

    async def test_rejected_renewal_is_not_retried(self):
        calls = await self.run_with_renewals([401])
        self.assertEqual(calls, ["claim", "renew", "release"])

    async def test_github_head_check_failure_does_not_cancel_a_review(self):
        def broken():
            raise httpx.ConnectError("github down")

        self.before = lambda lease: setattr(lease, "current", broken)
        self.assertEqual((await self.run_with_renewals([]))[-1], "finish")

    async def test_lost_sandbox_is_reported(self):
        import time
        from contextlib import asynccontextmanager
        from sprites import ExecError, NetworkError

        async def review(error, deadline):
            box = SimpleNamespace(run=AsyncMock(side_effect=error))
            guest = workspace.Workspace(box, time.monotonic() + deadline, policy().sandbox)

            @asynccontextmanager
            async def opened(*args):
                yield guest

            async def investigate(model, pr, data, anchors, make):
                # The harness turns tool exceptions into model-visible errors.
                with self.assertRaises(Exception):
                    await make(None).tools()[0].func(path="a.py")
                return dict(summary="s", comments=[], coverage=dict(mode="tools"))

            token = workspace.source.set(object())
            try:
                with patch.object(workspace, "open_workspace", opened), \
                        patch.object(investigation, "investigate", investigate):
                    return (await orchestrator.review("m", dict(title="t"), []))["coverage"].get("warning")
            finally:
                workspace.source.reset(token)

        self.assertEqual(await review(None, 0), orchestrator.SANDBOX_LOST)
        self.assertEqual(await review(NetworkError("gone"), 60), orchestrator.SANDBOX_LOST)
        self.assertIsNone(await review(ExecError("exit status 1", 1, b"", b""), 60))

    async def test_signed_delivery_reaches_dispatch_without_sqlite_queue(self):
        import hmac
        import time
        from fastapi.testclient import TestClient
        from garmrr.service.webhook import app
        from tests.test_render import render_env

        env = render_env()
        message = dict(delivery="abc", timestamp=int(time.time()), event="pull_request",
                       payload=dict(action="opened", installation=dict(id=1),
                                    repository=dict(full_name="org/repo"),
                                    pull_request=dict(number=2, head=dict(sha="a"*40))))
        data = json.dumps(message).encode()
        sig = hmac.digest(env["QUEUE_SECRET"].encode(), data, "sha256").hex()
        with patch.dict(os.environ, env), patch("garmrr.service.webhook.pool") as pool, \
                patch("garmrr.client.sandbox.expiry.reap", new_callable=AsyncMock), \
                patch.object(hosted, "dispatch", side_effect=["pending","done"]) as start, TestClient(app) as client:
            for code in (202, 200):
                res = client.post("/jobs", content=data, headers={"X-Garmrr-Signature":"sha256="+sig})
                self.assertEqual(res.status_code, code)
            pool.assert_not_called()
            self.assertEqual(start.await_args.args[1], (1,"org/repo",2,"review"))
