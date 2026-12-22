import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import yaml
from fastapi.testclient import TestClient

from garmrr.service import webhook
from garmrr.eval import replay
from garmrr.jobs.pipeline import review
from tests.test_integration import investigator


def render_env():
    service, = yaml.safe_load(Path("render.yaml").read_text())["services"]
    return {"COORDINATOR_URL": "https://worker.invalid"} | {item["key"]: item.get("value", "fixture" * 6) for item in service["envVars"] if item["key"] != "COORDINATOR_URL"}


class Render(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("garmrr.client.sandbox.expiry.reap", new_callable=AsyncMock))

    def test_private_routes_and_readiness(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {**render_env(), "STATE_DB": tmp + "/jobs.db"}
        ), TestClient(webhook.app) as client:
            self.assertEqual(client.get("/readyz").status_code, 200)
            for route in ("/review", "/answer", "/runs"):
                self.assertEqual(client.post(route, json={}).status_code, 404)
            self.assertEqual(client.post("/webhook", json={}).status_code, 404)

    async def test_inprocess_verification_uses_remote_shell(self):
        case = json.loads(Path("eval/cases/py-return-contract-caller.json").read_text())

        async def scripted(*args, **kwargs):
            if "candidates" in args[2]:
                bash = next(t for t in args[3] if t.name == "bash")
                await bash.execute(sink=None, args={"command": "python -m unittest discover -s tests"})
            return await investigator(*args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {**render_env(), "EXECUTION_BACKEND": "e2b", "SNAPSHOT_ROOT": tmp, "AGENT_URL": "http://invalid.invalid"}
        ), patch("garmrr.harness.session.live", scripted), patch(
            "e2b.AsyncSandbox.create", new_callable=AsyncMock
        ) as create:
            box = create.return_value
            box.commands.run.return_value = SimpleNamespace(stdout="test result")
            payload = dict(case, snapshot=replay.snapshot(case, Path(tmp)), rules=[], guidance={},
                           min_severity="medium", base_context={})
            result = await review(payload, replay.changed_files(*replay.trees(case)))
            self.assertEqual([r["stage"] for r in result["stages"]], ["plan", "investigate", "verify"])
            self.assertEqual(result["verified"], 1)
            self.assertEqual(len(result["comments"]), 1)
            create.assert_awaited_once()
            self.assertFalse(create.call_args.kwargs["allow_internet_access"])
            self.assertFalse(create.call_args.kwargs["network"]["allow_public_traffic"])
            self.assertIn("unittest discover", box.commands.run.call_args.args[0])
            box.kill.assert_awaited_once()

    def test_signed_queue_retry_waits_for_completion(self):
        import hmac
        import time
        from garmrr.jobs.queue import claim, finish
        from garmrr.storage.database import connect

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {**render_env(), "STATE_DB": tmp + "/jobs.db", "EMBEDDED_WORKER": "false", "GARMRR_COORDINATED":"false"}
        ), TestClient(webhook.app) as client:
            def send(offset=0):
                data = json.dumps(dict(
                    delivery="a-1", timestamp=int(time.time()) + offset, event="pull_request",
                    payload=dict(action="opened", repository=dict(full_name="owner/repo"),
                                 installation=dict(id=5), pull_request=dict(number=42)),
                )).encode()
                mac = hmac.digest(os.environ["QUEUE_SECRET"].encode(), data, "sha256").hex()
                return client.post("/jobs", content=data, headers={"X-Garmrr-Signature": "sha256=" + mac})

            self.assertEqual(client.post("/jobs").status_code, 401)
            self.assertEqual(send(-600).status_code, 401)
            self.assertEqual(send().status_code, 202)
            with connect() as db:
                job = claim(db)
                self.assertEqual(job.payload, (5, "owner/repo", 42, "review"))
                self.assertEqual(send().status_code, 202)
                finish(db, job)
                done = send()
                self.assertEqual(done.status_code, 200)
                self.assertEqual(done.headers["X-Garmrr-Done"], "a-1")
                self.assertIsNone(claim(db))

    async def test_sprite_cleanup_and_policy_before_upload(self):
        from unittest.mock import MagicMock
        from sprites import NetworkPolicy, PolicyRule
        from garmrr.client.sandbox.remote import sprite_shell
        from garmrr.settings import policy

        with patch.dict(os.environ, render_env()), patch("sprites.AsyncSpritesClient") as cls:
            client = cls.return_value.__aenter__.return_value
            box = MagicMock()
            client.create_sprite = AsyncMock(return_value=box)
            client.destroy_sprite = AsyncMock()
            box.update_network_policy = AsyncMock()
            box.get_network_policy = AsyncMock(return_value=NetworkPolicy())
            with self.assertRaises(RuntimeError):
                async with sprite_shell(b"secret", policy().sandbox):
                    self.fail("policy must fail closed")
            box.filesystem.assert_not_called()
            client.destroy_sprite.assert_awaited_once()
            box.get_network_policy.return_value = NetworkPolicy([PolicyRule(domain="garmrr.invalid", action="allow")])
            part = box.filesystem.return_value.__truediv__.return_value
            part.write_bytes = AsyncMock()
            box.run = AsyncMock(return_value=SimpleNamespace(stdout=b"test passed"))
            async with sprite_shell(b"tar", policy().sandbox) as run:
                self.assertEqual(await run("pytest"), "test passed")
            part.write_bytes.assert_awaited_once_with(b"tar")
            self.assertEqual(client.destroy_sprite.await_count, 2)
            import asyncio
            budget = SimpleNamespace(lifetime_seconds=0.02, command_seconds=1)
            async with sprite_shell(b"tar", budget) as run:
                await asyncio.sleep(0.05)
                self.assertEqual(client.destroy_sprite.await_count, 3)
                with self.assertRaises(TimeoutError):
                    await run("pytest")
            self.assertEqual(client.destroy_sprite.await_count, 3)

    async def test_sweep_only_expired_review_sprites(self):
        from garmrr.client.sandbox.expiry import sweep

        old = "garmrr-1000000000-" + "a" * 20
        live = "garmrr-9999999999-" + "b" * 20
        client = AsyncMock()
        client.list_sprites.return_value = SimpleNamespace(
            sprites=[SimpleNamespace(name=n) for n in [old, live, "garmrr-personal"]], has_more=False)
        await sweep(client)
        client.destroy_sprite.assert_awaited_once_with(old)

    async def test_embedded_controls_disabled(self):
        from garmrr.service.reviewer import authorize

        with patch.dict(os.environ, GARMRR_IN_PROCESS="true", GARMRR_RUN_TOKEN="secret"):
            self.assertFalse(await authorize(SimpleNamespace(headers={"authorization": "Bearer secret"}), None))
