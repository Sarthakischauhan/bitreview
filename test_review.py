import asyncio
import base64
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import agent
import worker

files = [{"filename": "a.py", "changes": 2, "patch": "@@ -4,2 +4,2 @@\n x\n-y\n+z"}]
finding = {"path": "a.py", "line": 5, "body": "Invalid return"}
pr = {
    "base": {"sha": "base"},
    "title": "test",
    "draft": False,
    "state": "open",
    "head": {"sha": "abc"},
}


class Tests(unittest.TestCase):
    def test_agent(self):
        with patch(
            "reviewer.ask",
            side_effect=[
                {"summary": "Change", "findings": [finding]},
                {"findings": [finding, finding, dict(finding, line=4)]},
            ],
        ):
            result = TestClient(agent.app).post("/review", json=dict(pr, files=files))
            self.assertEqual(
                result.json()["comments"],
                [dict(finding, side="RIGHT", body="**Medium** · Invalid return")],
            )

    def test_refuted(self):
        with patch(
            "reviewer.ask",
            side_effect=[
                {"summary": "Change", "findings": [finding]},
                {"findings": []},
            ],
        ):
            self.assertEqual(
                TestClient(agent.app)
                .post("/review", json=dict(pr, files=files))
                .json()["comments"],
                [],
            )

    def suggest(self, *found):
        diff = [{"filename": "a.py", "patch": "@@ -4,2 +4,3 @@\n x\n-y\n+z\n+w"}]
        with patch(
            "reviewer.ask",
            side_effect=[{"summary": "Change", "findings": found}, {"findings": found}],
        ):
            return (
                TestClient(agent.app)
                .post("/review", json=dict(pr, files=diff))
                .json()["comments"]
            )

    def test_suggestions(self):
        body = "**Medium** · Invalid return"
        fence = body + "\n\n```suggestion\n{}\n```"
        self.assertEqual(
            self.suggest(dict(finding, suggestion="return 1")),
            [dict(finding, side="RIGHT", body=fence.format("return 1"))],
        )
        ranged = dict(finding, line=6, start_line=5)
        self.assertEqual(
            self.suggest(dict(ranged, suggestion="a\nb")),
            [dict(ranged, start_side="RIGHT", side="RIGHT", body=fence.format("a\nb"))],
        )
        self.assertEqual(
            self.suggest(dict(finding, suggestion="@cache")),
            [dict(finding, side="RIGHT", body=fence.format("@cache"))],
        )
        plain = [dict(finding, side="RIGHT", body=body)]
        self.assertEqual(self.suggest(dict(finding, suggestion="```\nx")), plain)
        self.assertEqual(
            self.suggest(dict(finding, start_line=4, suggestion="x\ny")), plain
        )

    def test_min_severity(self):
        high = dict(finding, line=4, severity="high")
        changed = [dict(files[0], patch="@@ -4,2 +4,2 @@\n+w\n-y\n+z")]
        with patch(
            "reviewer.ask",
            side_effect=[
                {"summary": "Change", "findings": [finding, high]},
                {"findings": [finding, high]},
            ],
        ):
            result = TestClient(agent.app).post(
                "/review", json=dict(pr, files=changed, min_severity="high")
            )
        self.assertEqual([c["line"] for c in result.json()["comments"]], [4])

    def test_max_comments(self):
        scoped = [{"path": "*.py", "rules": ["Py."]}]
        config = {"max_comments": 1, "min_severity": "high", "path_rules": scoped}
        posts = self.simulate("abc", True, config, 3)
        self.assertEqual(len(json.loads(posts[0].content)["comments"]), 1)
        sent = self.review.call_args.args[0]
        self.assertEqual((sent["rules"], sent["guidance"]), (["Py."], {}))
        self.assertEqual(sent["min_severity"], "high")

    def simulate(self, sha, publish, config=None, found=1):
        posts = []

        def handle(req):
            if req.method == "POST":
                posts.append(req)
                return httpx.Response(201, json={})
            if req.url.path.endswith("/comments"):
                return httpx.Response(200, json=[])
            if req.url.path.endswith(".bitreview.json") and config:
                return httpx.Response(200, json=encode(json.dumps(config).encode()))
            if "/contents/" in req.url.path:
                return httpx.Response(404)
            if req.url.path.endswith("/files"):
                return httpx.Response(200, json=files)
            if req.url.path.endswith("/reviews"):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=dict(pr, head={"sha": sha}))

        db = sqlite3.connect(":memory:")
        db.execute("create table done(id text primary key)")
        with (
            httpx.Client(
                base_url="https://example.org", transport=httpx.MockTransport(handle)
            ) as api,
            patch.dict(os.environ, BOT_LOGIN="app[bot]"),
            patch(
                "worker.review",
                return_value={"summary": "Change", "comments": [finding] * found},
            ) as self.review,
        ):
            for _ in range(2):
                asyncio.run(worker.process(api, db, "/pulls/1", pr, publish))
        db.close()
        return posts

    def test_duplicate(self):
        self.assertEqual(len(self.simulate("abc", True)), 1)

    def test_stale(self):
        self.assertEqual(len(self.simulate("def", True)), 0)

    def test_dry(self):
        self.assertEqual(len(self.simulate("abc", False)), 0)

    def sweep(self, allow="", broken=()):
        scanned = []

        def handle(req):
            auth = req.headers["Authorization"].split()[1]
            if req.url.path == "/app/installations":
                self.assertEqual(auth, "jwt")
                if req.url.params["page"] == "1":
                    return httpx.Response(
                        200,
                        json=[{"id": 1}, {"id": 2, "suspended_at": "2026-01-01"}],
                        headers={"Link": '<https://api.github.com/x?page=2>; rel="next"'},
                    )
                return httpx.Response(200, json=[{"id": 3}])
            if req.method == "POST":
                token = "t" + req.url.path.split("/")[3]
                return httpx.Response(201, json={"token": token})
            if auth in broken:
                return httpx.Response(500)
            scanned.append(auth)
            return httpx.Response(200, json={"repositories": []})

        with (
            patch("worker.app_token", return_value="jwt"),
            patch.dict(os.environ, INSTALLATION_ID=allow),
        ):
            asyncio.run(worker.sweep(None, httpx.MockTransport(handle)))
        return scanned

    def test_installations_skip_suspended(self):
        self.assertEqual(self.sweep(), ["t1", "t3"])

    def test_allowlist(self):
        self.assertEqual(self.sweep(allow="3, 2"), ["t3"])

    def test_installation_error(self):
        self.assertEqual(self.sweep(broken=("t1",)), ["t3"])



def encode(content):
    return {
        "content": base64.b64encode(content).decode(),
        "size": len(content),
        "type": "file",
        "encoding": "base64",
    }


def load(config):
    from policy import settings

    content = json.dumps(config).encode()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=encode(content)))
    with httpx.Client(base_url="https://example.org", transport=transport) as api:
        return settings(api, "/repo", "base")


class PolicyTests(unittest.TestCase):
    def test_new_keys(self):
        good = {
            "path_rules": [{"path": "api/*", "rules": ["Check auth."]}],
            "guidance": [],
            "min_severity": "high",
            "max_comments": 10,
        }
        self.assertEqual(load(good), good)
        for bad in [
            {"path_rules": {"path": "x", "rules": []}},
            {"path_rules": [{"path": "x"}]},
            {"path_rules": [{"path": "x", "rules": [1]}]},
            {"path_rules": [{"path": "x", "rules": [], "extra": 1}]},
            {"path_rules": [{"path": "x", "rules": []}] * 31},
            {"guidance": "AGENTS.md"},
            {"guidance": [1]},
            {"guidance": ["x"] * 11},
            {"min_severity": "low"},
            {"min_severity": ["high"]},
            {"max_comments": 0},
            {"max_comments": 11},
            {"max_comments": True},
            {"max_comments": "5"},
            {"other": 1},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                load(bad)

    def test_path_rules(self):
        from policy import batch_rules

        config = {
            "rules": ["Base."],
            "path_rules": [
                {"path": "api/*", "rules": ["Auth."]},
                {"path": "*.sql", "rules": ["Index.", "Lock."]},
            ],
        }
        batch = lambda *names: [dict(filename=n) for n in names]
        self.assertEqual(batch_rules(config, batch("api/v/x")), ["Base.", "Auth."])
        self.assertEqual(batch_rules(config, batch("docs/a.md")), ["Base."])
        self.assertEqual(
            batch_rules(config, batch("m/1.sql", "api/a")),
            ["Base.", "Auth.", "Index.", "Lock."],
        )
        self.assertEqual(batch_rules({}, batch("a")), [])

    def test_guidance(self):
        from policy import guidance

        requested = []

        def handle(req):
            requested.append(req.url.path)
            if req.url.path.endswith("AGENTS.md"):
                return httpx.Response(200, json=encode(b"a" * 6000))
            if req.url.path.endswith("docs/RULES.md"):
                return httpx.Response(200, json=encode(b"b" * 6000))
            return httpx.Response(404)

        with httpx.Client(
            base_url="https://example.org", transport=httpx.MockTransport(handle)
        ) as api:
            found = guidance(
                api,
                "/repo",
                "base",
                ["../secret", "/etc/x", "AGENTS.md", "CLAUDE.md", "docs/RULES.md", "Z"],
            )
        self.assertEqual(list(found), ["AGENTS.md", "docs/RULES.md"])
        self.assertEqual(sum(map(len, found.values())), 8000)
        self.assertEqual(
            requested,
            [
                "/repo/contents/AGENTS.md",
                "/repo/contents/CLAUDE.md",
                "/repo/contents/docs/RULES.md",
            ],
        )

    def test_command(self):
        from policy import command

        self.assertEqual(
            command(
                [
                    dict(id=i, body="/bitreview", author_association=a)
                    for i, a in enumerate(
                        ["OWNER", "COLLABORATOR", "NONE", "CONTRIBUTOR"], 1
                    )
                ]
            ),
            2,
        )

    def test_exclusions_and_budget(self):
        from policy import select

        batch, skipped, excluded = select(
            [
                dict(filename="gen/file", patch="x"),
                dict(filename="logo"),
                *[dict(filename=str(n), patch="x" * 30000) for n in range(5)],
            ],
            {"exclude": ["gen/*"]},
        )
        self.assertEqual((len(batch), skipped, excluded), (4, 2, 1))

    def test_config_and_context(self):
        import base64

        from policy import base_context, settings

        def handle(req):
            self.assertEqual(req.url.params["ref"], "base")
            content = (
                b'{"automatic":false}'
                if req.url.path.endswith(".json")
                else b"def old(): pass"
            )
            return httpx.Response(
                200,
                json={
                    "content": base64.b64encode(content).decode(),
                    "size": len(content),
                    "type": "file",
                    "encoding": "base64",
                },
            )

        with httpx.Client(
            base_url="https://example.org", transport=httpx.MockTransport(handle)
        ) as api:
            self.assertFalse(settings(api, "/repo", "base")["automatic"])
            self.assertEqual(
                base_context(api, "/repo", "base", files)["a.py"]["text"],
                "def old(): pass",
            )

    def test_anchor(self):
        from reviewer import changes

        _, anchors = changes(
            [
                dict(
                    filename="x",
                    patch="@@ -3,2 +3,2 @@\n-a\n b\n+c\n@@ -20 +20 @@\n-d\n+e",
                )
            ]
        )
        self.assertEqual(anchors, {("x", 4), ("x", 20)})
