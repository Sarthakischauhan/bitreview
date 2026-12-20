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
