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

from garmrr.client.sandbox import workspace
from garmrr.harness.tools import repository
from garmrr.harness.tools.proxy import Proxy
from garmrr.harness.tools.verification import verification_tools
from garmrr.jobs import hosted, lease
from garmrr.harness import investigation, orchestrator
from garmrr.settings import policy


class Hosted(unittest.IsolatedAsyncioTestCase):
    async def test_claim_and_guard(self):
        tasks = set()
        job = (1, "org/repo", 2, "review")
        msg = dict(delivery="abc", event="issue_comment")
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, STATE_DB=root+"/db", REVIEW_WORKERS="1"):
            calls = []

            async def send(self_, action):
                calls.append(action)
                return {"claim":"claimed", "renew":"renewed", "finish":"done"}[action]

            async def handle(db, payload):
                self.assertEqual(payload, job)
                await lease.guard()

            with patch.object(hosted.Lease, "send", send):
                self.assertEqual(await hosted.dispatch(tasks, job, msg, handle), "pending")
                self.assertEqual(await hosted.dispatch(tasks, job, msg, handle), "pending")
                await asyncio.gather(*tasks)
            self.assertEqual(calls, ["claim","renew","finish"])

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

    async def test_lost_sandbox_is_reported(self):
        import time
        from contextlib import asynccontextmanager
        from sprites import ExecError, NetworkError

        async def coverage(error, deadline):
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

        self.assertEqual(await coverage(None, 0), orchestrator.SANDBOX_LOST)
        self.assertEqual(await coverage(NetworkError("gone"), 60), orchestrator.SANDBOX_LOST)
        self.assertIsNone(await coverage(ExecError("exit status 1", 1, b"", b""), 60))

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
