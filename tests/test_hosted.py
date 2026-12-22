import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from garmrr.services import hosted
from garmrr.adapters import coordinator as lease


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

    async def test_signed_delivery_reaches_dispatch_without_sqlite_queue(self):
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
        with patch.dict(os.environ, env), patch("garmrr.app.pool") as pool, \
                patch("garmrr.services.sandbox.reap", new_callable=AsyncMock), \
                patch.object(hosted, "dispatch", side_effect=["pending","done"]) as start, TestClient(create_app()) as client:
            for code in (202, 200):
                res = client.post("/jobs", content=data, headers={"X-Garmrr-Signature":"sha256="+sig})
                self.assertEqual(res.status_code, code)
            pool.assert_not_called()
            self.assertEqual(start.await_args.args[1], (1,"org/repo",2,"review"))
            os.environ["INSTALLATION_ID"] = "7"
            self.assertEqual(client.post("/jobs", content=data, headers={"X-Garmrr-Signature":"sha256="+sig}).status_code, 200)
            self.assertEqual(start.await_count, 2)

    def test_hosted_mode_requires_an_installation_list(self):
        from fastapi.testclient import TestClient
        from garmrr.app import create_app
        from tests.test_render import render_env

        with patch.dict(os.environ, render_env() | {"INSTALLATION_ID": ""}), self.assertRaisesRegex(RuntimeError, "INSTALLATION_ID"):
            with TestClient(create_app()):
                pass
