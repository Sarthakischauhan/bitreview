import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from garmrr.api.agent import app

AUTH = {"Authorization": "Bearer test-secret"}
PR = {"title": "Check change", "files": [{"filename": "x.py", "patch": "@@ -0,0 +1 @@\n+x"}]}


@patch.dict(os.environ, GARMRR_RUN_TOKEN="test-secret", OPENAI_API_KEY="fixture")
class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_harness_events_and_access(self):
        async def respond(harness, message):
            await harness.sink.emit("run_started", {"agent_id": harness.agent_id})
            await harness.sink.emit("run_completed", {"agent_id": harness.agent_id})
            return SimpleNamespace(
                output_text="Adds x.",
                usage=SimpleNamespace(model_dump=lambda: {}), tool_calls=[],
            )

        with patch("core_harness.CoreHarness.run", respond), patch("garmrr.api.agent.span") as span:
            response = await self.client.post("/review", json=PR)
        self.assertEqual(span.call_args.args, ("garmrr.review",))
        self.assertEqual(response.status_code, 200, response.text)
        stage, = response.json()["stages"]
        path = "/runs/" + stage["run_id"]
        self.assertEqual((await self.client.get(path)).status_code, 404)
        self.assertEqual((await self.client.get(path + "/events")).status_code, 404)
        status = (await self.client.get(path, headers=AUTH)).json()
        self.assertEqual(status["status"], "completed")
        self.assertEqual(status["session_id"], stage["session"])
        replay = await self.client.get(path + "/events?after=1", headers=AUTH)
        self.assertIn("run_completed", replay.text)
        self.assertNotIn("run_started", replay.text)
        generic = await self.client.post("/runs", headers=AUTH, json={"message": "hello"})
        self.assertEqual(generic.status_code, 403)

    async def test_cancel_active_stage(self):
        started = asyncio.get_running_loop().create_future()

        async def wait(harness, message):
            started.set_result(harness.agent_id)
            await asyncio.Event().wait()

        with patch("core_harness.CoreHarness.run", wait):
            review = asyncio.create_task(self.client.post("/review", json=PR))
            path = "/runs/" + await asyncio.wait_for(started, 3) + "/cancel"
            self.assertEqual((await self.client.post(path)).status_code, 404)
            cancelled = await self.client.post(path, headers=AUTH)
            self.assertEqual(cancelled.json()["status"], "cancelled")
            self.assertEqual((await asyncio.wait_for(review, 3)).status_code, 409)
