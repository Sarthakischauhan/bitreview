import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from garmrr.services import hosted
from garmrr.adapters.coordinator import Lease, active, guard


class LeaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_lease_blocks_publication(self):
        held = Lease((1, "a/b", 5, "review"), "x", None)
        held.send = AsyncMock(return_value="lost")
        token = active.set(held)
        try:
            with self.assertRaisesRegex(RuntimeError, "lease lost"):
                await guard()
        finally:
            active.reset(token)

    async def run_with_renewals(self, outcomes=(), **state):
        """Review with a coordinator that answers renewals with outcomes, then succeeds. state overrides the lease."""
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
            reply = {"claim": "claimed", "renew": "renewed", "finish": "done", "release": "released"}[action]
            return httpx.Response(outcome, json=dict(state=reply, generation=1), request=httpx.Request("POST", url))

        async def handle(db, job):
            await asyncio.wait_for(renewed.wait(), 5)
            calls.append("reviewed")

        lease = Lease((1, "o/r", 2, "review"), "d", None)
        with tempfile.TemporaryDirectory() as root, \
                patch.dict(os.environ, STATE_DB=root + "/db", COORDINATOR_URL="https://c.invalid", QUEUE_SECRET="q"), \
                patch.object(httpx.AsyncClient, "post", post), \
                patch("garmrr.adapters.coordinator.asyncio.sleep", lambda _: sleep(0.001)):
            await lease.send("claim")
            vars(lease).update(state)
            await hosted.execute((1, "o/r", 2, "review"), lease, handle)
        return calls

    async def test_coordinator_blips_do_not_cancel_a_review(self):
        calls = await self.run_with_renewals([httpx.ReadTimeout("blip"), 503])
        self.assertIn("reviewed", calls)
        self.assertEqual(calls[-1], "finish")
        self.assertNotIn("release", calls)

    async def test_retries_stop_before_the_lease_can_be_reclaimed(self):
        calls = await self.run_with_renewals([httpx.ReadTimeout("down")], until=0)
        self.assertEqual(calls, ["claim", "renew", "release"])

    async def test_rejected_renewal_is_not_retried(self):
        calls = await self.run_with_renewals([401])
        self.assertEqual(calls, ["claim", "renew", "release"])

    async def test_github_head_check_failure_does_not_cancel_a_review(self):
        def broken():
            raise httpx.ConnectError("github down")

        self.assertEqual((await self.run_with_renewals(current=broken))[-1], "finish")
