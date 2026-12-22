import asyncio
import io
import json
import os
import re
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
            guest = workspace.Guest(None, 0)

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
            guest = workspace.Workspace(workspace.Guest(box, time.monotonic() + deadline), None, policy().sandbox)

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

    async def test_commands_cannot_change_the_evidence(self):
        from contextlib import asynccontextmanager

        opened, closed = [], []

        class Box:
            """Run guest commands for real in a private directory standing in for /tmp."""

            def __init__(self, root):
                self.root = root

            def local(self, value):
                value = value.decode() if isinstance(value, bytes) else str(value)
                return re.sub(r"/tmp(?=[/\"])", self.root, value)

            def filesystem(self, _):
                box = self

                class Remote:
                    def __truediv__(self, path):
                        async def write(data):
                            data = data if path.endswith(".json") or ".part-" in path else box.local(data).encode()
                            Path(box.local(path)).write_bytes(data)
                        return SimpleNamespace(write_bytes=write)
                return Remote()

            async def run(self, *args, timeout, cwd=None, **kwargs):
                args = [sys.executable if a == "python3" else self.local(a) for a in args]
                out = subprocess.run(args, cwd=cwd and self.local(cwd), capture_output=True, timeout=timeout, check=True)
                return SimpleNamespace(stdout=out.stdout)

        def archive(revision):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w:gz") as bundle:
                entry = tarfile.TarInfo("repo/a.py")
                entry.size = len(revision)
                bundle.addfile(entry, io.BytesIO(revision.encode()))
            return [data.getvalue()]

        @asynccontextmanager
        async def sprite(budget):
            import time

            with tempfile.TemporaryDirectory() as root:
                opened.append(budget.lifetime_seconds)
                try:
                    yield Box(root), time.monotonic() + budget.lifetime_seconds
                finally:
                    closed.append(root)

        streams = SimpleNamespace(archive=archive, history=lambda: [])
        code = Path(repository.__file__).read_bytes()
        with patch.object(workspace, "sprite_instance", sprite):
            async with workspace.open_workspace(streams, code, [], policy().sandbox) as guest:
                tools = {t.name: t.func for t in Proxy(guest, None, policy()).tools()}
                self.assertIn("head", await tools["read_file"](path="a.py"))
                self.assertEqual(len(opened), 1)  # No shell Sprite until a command needs one.
                out = await guest.bash("cat a.py ../base/a.py; echo forged | tee a.py ../base/a.py ../../repository.py")
                self.assertTrue(out.startswith("headbase"), out)
                self.assertIn("forged", await guest.bash("cat a.py"))
                self.assertIn(": head", await tools["read_file"](path="a.py"))
                self.assertIn(": base", await tools["read_base_version"](path="a.py"))
                self.assertFalse(guest.lost)
                self.assertEqual(len(opened), 2)
                self.assertLessEqual(opened[1], opened[0])
            self.assertEqual(len(closed), 2)

    async def test_shell_that_cannot_start_is_reported(self):
        guest = workspace.Workspace(workspace.Guest(None, 0), AsyncMock(side_effect=ValueError("no")), policy().sandbox)
        with self.assertRaises(ValueError):
            await guest.bash("true")
        self.assertTrue(guest.lost)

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
