import asyncio
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

from garmrr.services import jobs
from garmrr.adapters import coordinator as lease


class JobRunner(unittest.IsolatedAsyncioTestCase):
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

            with patch.object(jobs.Lease, "send", send):
                self.assertEqual(await jobs.dispatch(tasks, job, msg, handle), "pending")
                self.assertEqual(await jobs.dispatch(tasks, job, msg, handle), "pending")
                await asyncio.gather(*tasks)
            self.assertEqual(calls, ["claim","renew","finish"])

    async def test_stopping_the_server_unwinds_a_running_review(self):
        tasks, calls, started = set(), [], asyncio.Event()
        loop = asyncio.get_running_loop()

        async def send(self_, action):
            calls.append(action)
            return {"claim": "claimed", "renew": "renewed", "release": "released"}[action]

        async def handle(db, payload):
            loop.call_soon_threadsafe(started.set)
            try:
                await asyncio.sleep(30)
            finally:
                await asyncio.sleep(0.05)
                calls.append("cleaned up")

        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, STATE_DB=root + "/db", REVIEW_WORKERS="1"), \
                patch.object(jobs.Lease, "send", send):
            await jobs.dispatch(tasks, (1, "org/repo", 2, "review"), dict(delivery="abc", event="issue_comment"), handle)
            await asyncio.wait_for(started.wait(), 5)
            await asyncio.wait_for(jobs.stop(tasks), 5)
        self.assertEqual(calls, ["claim", "cleaned up", "release"])

    async def test_a_review_whose_thread_has_not_started_is_stopped_too(self):
        calls, gate, to_thread = [], threading.Event(), asyncio.to_thread

        async def send(self_, action):
            calls.append(action)
            return {"claim": "claimed", "renew": "renewed", "release": "released"}[action]

        async def handle(db, payload):
            await asyncio.sleep(0.5)
            calls.append("reviewed")

        async def late(run):
            await to_thread(lambda: (gate.wait(5), run()))

        tasks = set()
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, STATE_DB=root + "/db", REVIEW_WORKERS="1"), \
                patch.object(jobs.Lease, "send", send), patch.object(jobs.asyncio, "to_thread", late):
            await jobs.dispatch(tasks, (1, "org/repo", 2, "review"), dict(delivery="abc", event="issue_comment"), handle)
            await asyncio.sleep(0.05)
            asyncio.get_running_loop().call_later(0.05, gate.set)
            await asyncio.wait_for(jobs.stop(tasks), 5)
        self.assertEqual(calls, ["claim", "release"])

    async def test_signed_delivery_reaches_dispatch(self):
        import hmac
        import time
        from fastapi.testclient import TestClient
        from garmrr.app import create_app
        from tests.test_render import render_env

        env = render_env()
        message = dict(delivery="abc", timestamp=int(time.time()), event="pull_request",
                       payload=dict(action="opened", installation=dict(id=1),
                                    repository=dict(full_name="org/repo"),
                                    pull_request=dict(number=2, head=dict(sha="a"*40))))
        data = json.dumps(message).encode()
        sig = hmac.digest(env["QUEUE_SECRET"].encode(), data, "sha256").hex()
        with patch.dict(os.environ, env), \
                patch("garmrr.services.sandbox.reap", new_callable=AsyncMock), \
                patch.object(jobs, "dispatch", side_effect=["pending","done"]) as start, TestClient(create_app()) as client:
            for code in (202, 200):
                res = client.post("/jobs", content=data, headers={"X-Garmrr-Signature":"sha256="+sig})
                self.assertEqual(res.status_code, code)
            self.assertEqual(start.await_args.args[1], (1,"org/repo",2,"review"))
            os.environ["INSTALLATION_ID"] = "7"
            self.assertEqual(client.post("/jobs", content=data, headers={"X-Garmrr-Signature":"sha256="+sig}).status_code, 200)
            self.assertEqual(start.await_count, 2)

    def test_startup_requires_an_installation_list(self):
        from fastapi.testclient import TestClient
        from garmrr.app import create_app
        from tests.test_render import render_env

        with patch.dict(os.environ, render_env() | {"INSTALLATION_ID": ""}), self.assertRaisesRegex(RuntimeError, "INSTALLATION_ID"):
            with TestClient(create_app()):
                pass
