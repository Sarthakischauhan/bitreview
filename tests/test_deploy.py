import os
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import jwt
from garmrr.github import app
from garmrr.api import webhook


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
        response = TestClient(webhook.app).get("/healthz")
        self.assertEqual(response.json(), {"ok": True})

    def test_readiness_checks_worker_and_agent(self):
        from tempfile import TemporaryDirectory
        import httpx

        with TemporaryDirectory() as tmp, patch.dict(
            os.environ, STATE_DB=tmp + "/jobs.db", WEBHOOK_SECRET="fixture", EMBEDDED_WORKER="true"
        ), TestClient(webhook.app) as client, patch("httpx.AsyncClient.get") as get:
            get.return_value = httpx.Response(200, json={"ok": True})
            self.assertEqual(client.get("/readyz").status_code, 200)
            get.side_effect = httpx.ConnectError("offline")
            self.assertEqual(client.get("/readyz").status_code, 503)
            webhook.app.state.threads = []
            self.assertEqual(client.get("/readyz").status_code, 503)

    def test_only_required_values_staged_in_dry_run(self):
        from deploy.stage_secrets import collect

        data = collect(dict(APP_ID="42", BOT_LOGIN="bot", WEBHOOK_SECRET="x"*32,
                            OPENAI_API_KEY="fixture", PUBLISH="true", UNRELATED="private",
                            REVIEW_MODEL_VERIFY="anthropic:example", ANTHROPIC_API_KEY="other"),
                       "-----BEGIN PRIVATE KEY-----")
        self.assertEqual(data["PUBLISH"], "false")
        self.assertNotIn("UNRELATED", data)
        self.assertIn("ANTHROPIC_API_KEY", data)

    def test_ingress_contract(self):
        from deploy.check_ingress import check
        from tempfile import TemporaryDirectory
        import httpx

        with TemporaryDirectory() as tmp, patch.dict(
            os.environ, STATE_DB=tmp + "/jobs.db", WEBHOOK_SECRET="fixture", EMBEDDED_WORKER="true"
        ), TestClient(webhook.app) as client, patch("httpx.AsyncClient.get") as get, patch.object(
            webhook, "enqueue"
        ) as enqueue:
            get.return_value = httpx.Response(200, json={"ok": True})
            check(client, "fixture")
            with self.assertRaisesRegex(SystemExit, "expected 202, got 401"):
                check(client, "different")
            enqueue.assert_not_called()
