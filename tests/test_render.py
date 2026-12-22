import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import yaml
from fastapi.testclient import TestClient

from garmrr.adapters.agent_client import mount
from garmrr.api import webhook
from garmrr.api.agent import app as agent_app
from evals import replay
from garmrr.services.pull_request import review
from tests.test_integration import investigator


def render_env():
    service, = yaml.safe_load(Path("render.yaml").read_text())["services"]
    values = {item["key"]: item.get("value", "fixture" * 6) for item in service["envVars"]}
    return values | {"COORDINATOR_URL": "https://worker.invalid", "INSTALLATION_ID": "1, 5"}


class Render(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("garmrr.adapters.sandbox.sprites.reap", new_callable=AsyncMock))

    def test_private_routes_and_readiness(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {**render_env(), "STATE_DB": tmp + "/jobs.db"}
        ), TestClient(webhook.app) as client:
            self.assertEqual(client.get("/readyz").status_code, 200)
            for route in ("/review", "/answer", "/runs"):
                self.assertEqual(client.post(route, json={}).status_code, 404)
            self.assertEqual(client.post("/webhook", json={}).status_code, 404)

    async def test_in_process_agent_runs_proofs_in_a_sandbox(self):
        case = json.loads(Path("evals/cases/py-return-contract-caller.json").read_text())

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {**render_env(), "EXECUTION_BACKEND": "docker", "SNAPSHOT_ROOT": tmp, "AGENT_URL": "http://invalid.invalid"}
        ), patch("garmrr.adapters.symphony.live", investigator), patch(
            "garmrr.adapters.sandbox.docker.docker", new_callable=AsyncMock, return_value="test result"
        ) as docker:
            payload = dict(case, snapshot=replay.snapshot(case, Path(tmp)), rules=[], guidance={},
                           min_severity="medium", base_context={})
            mount(agent_app)
            result = await review(payload, replay.changed_files(*replay.trees(case)))
            self.assertEqual([r["stage"] for r in result["stages"]], ["review"])
            self.assertEqual(len(result["comments"]), 1)
            commands = [call.args for call in docker.await_args_list]
            self.assertEqual([c[0] for c in commands], ["run", "exec", *["exec"] * 4, "rm"])
            self.assertIn("unittest discover", commands[2][-1])

    def test_signed_queue_retry_waits_for_completion(self):
        import hmac
        import time
        from garmrr.repositories.jobs import claim, finish
        from garmrr.repositories.database import connect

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

    async def test_sprites_start_blocked_and_are_always_deleted(self):
        import asyncio
        from unittest.mock import MagicMock
        from sprites import NetworkPolicy, PolicyRule
        from garmrr.adapters.sandbox.sprites import create_sprite

        with patch.dict(os.environ, render_env()), patch("sprites.AsyncSpritesClient") as cls:
            client = cls.return_value.__aenter__.return_value
            box = MagicMock()
            client.create_sprite = AsyncMock(return_value=box)
            client.destroy_sprite = AsyncMock()
            box.update_network_policy = AsyncMock()
            box.get_network_policy = AsyncMock(return_value=NetworkPolicy())
            with self.assertRaisesRegex(RuntimeError, "network policy"):
                async with create_sprite(60):
                    self.fail("policy must fail closed")
            client.destroy_sprite.assert_awaited_once()
            box.get_network_policy.return_value = NetworkPolicy([PolicyRule(domain="garmrr.invalid", action="allow")])
            box.run = AsyncMock(return_value=SimpleNamespace(stdout=b"test passed"))
            async with create_sprite(60) as sprite:
                self.assertEqual(await sprite.run("pytest"), "test passed")
            self.assertEqual(client.destroy_sprite.await_count, 2)
            async with create_sprite(0.02) as sprite:
                await asyncio.sleep(0.05)
                self.assertEqual(client.destroy_sprite.await_count, 3)
                with self.assertRaises(TimeoutError):
                    await sprite.run("pytest")
                self.assertTrue(sprite.lost)
            self.assertEqual(client.destroy_sprite.await_count, 3)

    async def test_sweep_only_expired_review_sprites(self):
        from garmrr.adapters.sandbox.sprites import sweep

        old = "garmrr-1000000000-" + "a" * 20
        live = "garmrr-9999999999-" + "b" * 20
        client = AsyncMock()
        client.list_sprites.return_value = SimpleNamespace(
            sprites=[SimpleNamespace(name=n) for n in [old, live, "garmrr-personal"]], has_more=False)
        await sweep(client)
        client.destroy_sprite.assert_awaited_once_with(old)

    async def test_embedded_controls_disabled(self):
        from garmrr.api.agent import authorize

        with patch.dict(os.environ, GARMRR_IN_PROCESS="true", GARMRR_RUN_TOKEN="secret"):
            self.assertFalse(await authorize(SimpleNamespace(headers={"authorization": "Bearer secret"}), None))
