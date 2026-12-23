import os
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import jwt
from garmrr.adapters.github import auth as app
from garmrr.api import webhook
from garmrr.app import create_app

ROOT = Path(__file__).parents[1]


class Deploy(unittest.TestCase):
    def test_key_from_environment(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        with patch.dict(os.environ, APP_ID="42", APP_PRIVATE_KEY=pem):
            token = app.app_token()
        claims = jwt.decode(token, key.public_key(), algorithms=["RS256"])
        self.assertEqual(claims["iss"], "42")

    def test_api_url(self):
        with patch.dict(os.environ, GITHUB_API_URL="http://github.local"):
            with app.client("t") as api:
                self.assertEqual(str(api.base_url), "http://github.local")

    def test_health(self):
        response = TestClient(create_app()).get("/healthz")
        self.assertEqual(response.json(), {"ok": True})

    def test_readiness_needs_live_workers(self):
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace

        with TemporaryDirectory() as tmp, patch.dict(os.environ, STATE_DB=tmp + "/jobs.db", WEBHOOK_SECRET="fixture"):
            app = create_app()
            with TestClient(app) as client:
                self.assertEqual(client.get("/readyz").status_code, 200)
                self.assertEqual(client.post("/jobs", json={}).status_code, 404)
                app.state.threads = [SimpleNamespace(is_alive=lambda: False)]
                self.assertEqual(client.get("/readyz").status_code, 503)

    def test_startup_refuses_incomplete_settings(self):
        hosted = dict(COORDINATOR_URL="https://w.invalid", QUEUE_SECRET="q" * 32, INSTALLATION_ID="1")
        for env, reason in (
            ({}, "WEBHOOK_SECRET"),
            (dict(WEBHOOK_SECRET="x", EXECUTION_BACKEND="sprites"), "SPRITES_TOKEN"),
            (dict(hosted, COORDINATOR_URL="http://w.invalid"), "HTTPS"),
            (dict(hosted, COORDINATOR_URL="http://127.0.0.1:8787"), "HTTPS"),
            (dict(hosted, QUEUE_SECRET="short"), "QUEUE_SECRET"),
            (dict(hosted, INSTALLATION_ID=" "), "INSTALLATION_ID"),
            (dict(hosted, REPO_TOOLS="true"), "Sprites backend"),
            (dict(hosted, REVIEW_WORKERS="0"), "REVIEW_WORKERS"),
        ):
            with self.subTest(reason=reason), patch.dict(os.environ, env, clear=True), \
                    self.assertRaisesRegex(RuntimeError, reason), TestClient(create_app()):
                pass

    def test_containers_may_talk_plain_http(self):
        env = dict(COORDINATOR_URL="http://edge:8787", QUEUE_SECRET="q" * 32, INSTALLATION_ID="1")
        with patch.dict(os.environ, env, clear=True), TestClient(create_app()) as client:
            self.assertEqual(client.get("/readyz").status_code, 200)

    def test_compose_gives_each_service_only_its_own_secrets(self):
        services = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
        self.assertEqual(set(services), {"edge", "garmrr", "tunnel"})
        self.assertEqual(set(services["edge"]["environment"]), {"BACKEND_URL", "WEBHOOK_SECRET", "QUEUE_SECRET"})
        self.assertNotIn("WEBHOOK_SECRET", services["garmrr"]["environment"])
        self.assertNotIn("environment", services["tunnel"])
        self.assertNotIn("ports", services["garmrr"])

    def test_only_required_values_staged_in_dry_run(self):
        from deploy.stage_secrets import collect

        data = collect(dict(APP_ID="42", BOT_LOGIN="bot", WEBHOOK_SECRET="x"*32,
                            OPENAI_API_KEY="fixture", PUBLISH="true", UNRELATED="private",
                            REVIEW_MODEL_ANSWER="anthropic:example", ANTHROPIC_API_KEY="other"),
                       "-----BEGIN PRIVATE KEY-----")
        self.assertEqual(data["PUBLISH"], "false")
        self.assertNotIn("UNRELATED", data)
        self.assertIn("ANTHROPIC_API_KEY", data)

    def test_ingress_contract(self):
        from deploy.check_ingress import check
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp, patch.dict(
            os.environ, STATE_DB=tmp + "/jobs.db", WEBHOOK_SECRET="fixture"
        ), TestClient(create_app()) as client, patch.object(webhook, "enqueue") as enqueue:
            check(client, "fixture")
            with self.assertRaisesRegex(SystemExit, "expected 202, got 401"):
                check(client, "different")
            enqueue.assert_not_called()


class DeploymentRegression(unittest.TestCase):
    def test_staging_uses_selected_yaml_without_pinning_defaults(self):
        import tempfile
        from pathlib import Path
        from deploy.stage_secrets import collect

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "operator.yaml"
            path.write_text("defaults: {provider: anthropic, model: example}")
            values = dict(GARMRR_RUN_CONFIG=str(path), APP_ID="42", BOT_LOGIN="bot",
                          WEBHOOK_SECRET="s"*32, ANTHROPIC_API_KEY="test")
            data = collect(values, "-----BEGIN PRIVATE KEY-----")
            self.assertIn("ANTHROPIC_API_KEY", data)
            self.assertFalse(any(k.startswith("REVIEW_MODEL") for k in data))

    def test_structured_severity_wins(self):
        from garmrr.models.comment import rank
        medium = dict(severity="medium", body="**High** retry count", proven=True)
        high = dict(severity="high", body="Lost payment")
        self.assertEqual(rank([medium, high]), [high, medium])
