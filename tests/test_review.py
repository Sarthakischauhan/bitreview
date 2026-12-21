import asyncio
import base64
import hashlib
import hmac
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from garmrr.service import reviewer as service
from garmrr.client.github import threads
from garmrr.jobs import pipeline
from garmrr.service import webhook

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
            "garmrr.harness.orchestrator.ask",
            side_effect=[
                {"summary": "Change", "findings": [finding]},
                {"findings": [finding, finding, dict(finding, line=4)]},
            ],
        ):
            result = TestClient(service.app).post("/review", json=dict(pr, files=files))
            self.assertEqual(
                result.json()["comments"],
                [dict(finding, side="RIGHT", body="Invalid return")],
            )

    def test_distinct_findings_on_same_line(self):
        second = dict(finding, body="Caller loses its pending update")
        with patch(
            "garmrr.harness.orchestrator.ask",
            side_effect=[
                {"summary": "Change", "findings": [finding, second]},
                {"findings": [finding, second, finding]},
            ],
        ):
            result = TestClient(service.app).post("/review", json=dict(pr, files=files)).json()
        self.assertEqual([c["body"] for c in result["comments"]],
                         [item["body"] for item in (finding, second)])
        self.assertEqual(result["suppressed"][0]["reason"], "duplicate")

    def test_refuted(self):
        with patch(
            "garmrr.harness.orchestrator.ask",
            side_effect=[
                {"summary": "Change", "findings": [finding]},
                {"findings": []},
            ],
        ):
            self.assertEqual(
                TestClient(service.app)
                .post("/review", json=dict(pr, files=files))
                .json()["comments"],
                [],
            )

    def suggest(self, *found):
        diff = [{"filename": "a.py", "patch": "@@ -4,2 +4,3 @@\n x\n-y\n+z\n+w"}]
        with patch(
            "garmrr.harness.orchestrator.ask",
            side_effect=[{"summary": "Change", "findings": found}, {"findings": found}],
        ):
            return (
                TestClient(service.app)
                .post("/review", json=dict(pr, files=diff))
                .json()["comments"]
            )

    def test_suggestions(self):
        body = "Invalid return"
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
            self.suggest(dict(finding, start_line=4, suggestion="x\ny")),
            [dict(plain[0], start_line=4, start_side="RIGHT")]
        )

    def test_plain_ranges_and_invalid_fallback(self):
        ranged = dict(finding, start_line=4, line=6)
        self.assertEqual(self.suggest(ranged), [dict(ranged, side="RIGHT", start_side="RIGHT")])
        for start in (1, 6, 7, True):
            self.assertEqual(self.suggest(dict(ranged, start_line=start, suggestion="bad")),
                             [dict(finding, line=6, side="RIGHT")])

    def test_verifier_omitting_start_keeps_original_block(self):
        with patch("garmrr.harness.orchestrator.ask", side_effect=[
            {"summary": "Change", "findings": [dict(finding, start_line=4)]},
            {"findings": [finding]},
        ]):
            result = TestClient(service.app).post("/review", json=dict(pr, files=files)).json()
        self.assertEqual(result["comments"], [dict(finding, start_line=4, side="RIGHT", start_side="RIGHT")])
        self.assertFalse(result["rejected"])

    def test_min_severity(self):
        high = dict(finding, line=4, severity="high")
        changed = [dict(files[0], patch="@@ -4,2 +4,2 @@\n+w\n-y\n+z")]
        with patch(
            "garmrr.harness.orchestrator.ask",
            side_effect=[
                {"summary": "Change", "findings": [finding, high]},
                {"findings": [finding, high]},
            ],
        ):
            result = TestClient(service.app).post(
                "/review", json=dict(pr, files=changed, min_severity="high")
            )
        self.assertEqual([c["line"] for c in result.json()["comments"]], [4])

    def test_publish_separate_inline_threads_on_head(self):
        block = dict(finding, side="RIGHT", start_line=4, start_side="RIGHT")
        other = dict(finding, side="RIGHT", body="Another defect")
        posts = self.simulate("abc", True, comments=[
            dict(other, severity="medium"), dict(block, severity="high")])
        review = json.loads(posts[0].content)
        self.assertEqual(review["commit_id"], "abc")
        self.assertEqual(review["comments"], [block, other])
        self.assertNotIn("Change", review["body"])

    def test_request_budget_splits_and_skips_only_oversized_files(self):
        from garmrr.settings import RunPolicy
        budget = RunPolicy(request_chars=700)
        changed = [dict(filename=name, patch="@@ -0,0 +1 @@\n+" + "x" * n)
                   for name, n in [("huge", 800), ("escaped", 680), ("a", 300), ("b", 300)]]
        with patch("garmrr.config.policy", return_value=budget), patch.object(
            pipeline, "policy", return_value=budget
        ), patch(__name__ + ".files", changed):
            post, = self.simulate("abc", True)
        self.assertEqual([call.args[1][0]["filename"] for call in self.review.call_args_list], ["a", "b"])
        self.assertIn("2 skipped", json.loads(post.content)["body"])

    def test_uncapped_publication(self):
        posts = self.simulate("abc", True, found=17)
        self.assertEqual(len(json.loads(posts[0].content)["comments"]), 17)

    def test_legacy_max_comments_ignored(self):
        scoped = [{"path": "*.py", "rules": ["Py."]}]
        config = {"max_comments": 1, "min_severity": "high", "path_rules": scoped}
        posts = self.simulate("abc", True, config, 13)
        self.assertEqual(len(json.loads(posts[0].content)["comments"]), 13)
        sent = self.review.call_args.args[0]
        self.assertEqual((sent["rules"], sent["guidance"]), (["Py."], {}))
        self.assertEqual(sent["min_severity"], "high")

    def simulate(self, sha, publish, config=None, found=1, comments=None):
        posts = []

        def handle(req):
            if req.method == "POST":
                posts.append(req)
                return httpx.Response(201, json={})
            if req.url.path.endswith("/comments"):
                return httpx.Response(200, json=[])
            if req.url.path.endswith(".garmrr.json") and config:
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
                "garmrr.jobs.pipeline.review",
                return_value={"summary": "Change", "comments": comments or [dict(finding, line=i + 1) for i in range(found)]},
            ) as self.review,
        ):
            for _ in range(2):
                asyncio.run(pipeline.process(api, db, "/pulls/1", pr, publish))
        db.close()
        return posts

    def test_duplicate(self):
        self.assertEqual(len(self.simulate("abc", True)), 1)

    def test_stale(self):
        self.assertEqual(len(self.simulate("def", True)), 0)

    def test_dry(self):
        self.assertEqual(len(self.simulate("abc", False)), 0)

    def bot(self, db, head="abc", issue=(), inline=(), compare=None, changed=files):
        posts, compared = [], []

        def handle(req):
            path = req.url.path
            if req.method == "POST":
                posts.append((path, json.loads(req.content)))
                return httpx.Response(201, json={})
            if path.endswith("/reactions"):
                return httpx.Response(200, json=[])
            if path.endswith("/comments"):
                listed = issue if "issues" in path else inline
                return httpx.Response(200, json=list(listed))
            if "/compare/" in path:
                compared.append(path)
                return httpx.Response(200 if compare else 404, json=compare)
            if "/contents/" in path:
                return httpx.Response(404)
            if path.endswith("/files"):
                return httpx.Response(200, json=changed)
            if path.endswith("/reviews"):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=dict(pr, head={"sha": head}))

        with (
            httpx.Client(
                base_url="https://example.org", transport=httpx.MockTransport(handle)
            ) as api,
            patch.dict(os.environ, BOT_LOGIN="app[bot]"),
            patch(
                "garmrr.jobs.pipeline.review",
                return_value={"summary": "Change", "comments": [finding]},
            ) as self.review,
        ):
            current = dict(pr, head={"sha": head})
            asyncio.run(pipeline.process(api, db, "/pulls/1", current, True))
        self.compared = compared
        return posts

    def state(self, sha=None):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table done(id text primary key)")
        if sha:
            db.execute("create table reviewed(path text primary key, sha text)")
            db.execute("insert into reviewed values ('True:/pulls/1', ?)", (sha,))
        return db

    def test_paused(self):
        db = self.state()
        said = [dict(id=1, body="/garmrr pause", author_association="OWNER")]
        self.assertEqual(self.bot(db, issue=said), [])
        said.append(dict(id=2, body="/garmrr", author_association="MEMBER"))
        self.assertEqual([p for p, _ in self.bot(db, issue=said)], ["/pulls/1/reviews"])
        self.assertEqual(self.bot(db, head="def", issue=said), [])

    def test_incremental(self):
        two = files + [dict(files[0], filename="b.py")]
        ahead = {"status": "ahead", "files": [{"filename": "b.py"}, {"filename": "c"}]}
        db = self.state("0123456789")
        posts = self.bot(db, head="def", compare=ahead, changed=two)
        self.assertEqual(self.compared, ["/compare/0123456789...def"])
        sent = self.review.call_args.args[1]
        self.assertEqual([f["filename"] for f in sent], ["b.py"])
        self.assertIn("incremental since 0123456", posts[0][1]["body"])
        self.assertEqual(db.execute("select sha from reviewed").fetchone(), ("def",))
        forced = dict(ahead, status="diverged")
        for diff, said in [(forced, []), (ahead, ["/garmrr full"])]:
            issue = [dict(id=1, body=b, author_association="OWNER") for b in said]
            posts = self.bot(self.state("0"), "def", issue, compare=diff, changed=two)
            self.assertEqual(len(self.review.call_args.args[1]), 2)
            self.assertNotIn("incremental", posts[0][1]["body"])

    def test_repeated_inline(self):
        mine = dict(finding, id=7, user={"login": "app[bot]"})
        posts = self.bot(self.state(), inline=[mine])
        self.assertEqual(posts[0][1]["comments"], [])
        posts = self.bot(self.state(), inline=[dict(mine, user={"login": "dev"})])
        self.assertEqual(posts[0][1]["comments"], [finding])

    def test_help(self):
        db = self.state()
        said = [
            dict(id=1, body="/garmrr help", author_association="OWNER"),
            dict(id=2, body="/garmrr help", author_association="NONE"),
        ]
        posts = self.bot(db, issue=said) + self.bot(db, issue=said)
        replies = [body for path, body in posts if "issues" in path]
        self.assertEqual(len(replies), 1)
        self.assertIn("/garmrr pause", replies[0]["body"])

    def handle(self, job, allow=""):
        seen = []

        def respond(req):
            seen.append((req.method, req.url.path, req.headers["Authorization"]))
            if req.method == "POST":
                return httpx.Response(201, json={"token": "t1"})
            return httpx.Response(200, json=dict(pr, number=7))

        with (
            patch("garmrr.client.github.app.app_token", return_value="jwt"),
            patch("garmrr.jobs.pipeline.process") as process,
            patch("garmrr.client.github.threads.answer") as answer,
            patch.dict(os.environ, INSTALLATION_ID=allow, PUBLISH="true"),
        ):
            asyncio.run(pipeline.handle(None, job, httpx.MockTransport(respond)))
        return seen, process, answer

    def test_handle_review(self):
        seen, process, answer = self.handle((1, "o/r", 7, "review"))
        self.assertEqual(
            seen,
            [
                ("POST", "/app/installations/1/access_tokens", "Bearer jwt"),
                ("GET", "/repos/o/r/pulls/7", "Bearer t1"),
            ],
        )
        self.assertEqual(process.call_args.args[2:], ("/repos/o/r/pulls/7", dict(pr, number=7), True))
        answer.assert_not_called()

    def test_handle_chat(self):
        _, process, answer = self.handle((1, "o/r", 7, "chat"))
        process.assert_not_called()
        self.assertEqual(answer.call_args.args[2], "/repos/o/r/pulls/7")

    def test_allowlist(self):
        seen, process, _ = self.handle((1, "o/r", 7, "review"), allow="3, 2")
        self.assertEqual((seen, process.called), ([], False))


class ChatTests(unittest.TestCase):
    def thread(self, *replies, root=1):
        bot = dict(id=root, body="Bug", path="a.py", diff_hunk="@@ x", user={"login": "app[bot]"})
        return [bot] + [
            dict(id=root + i, in_reply_to_id=root, body=b, author_association=a, user=u)
            for i, (u, a, b) in enumerate(replies, 1)
        ]

    def run_chat(self, comments, publish=True, answers=({"answer": "It returns None."},)):
        posts = []

        def handle(req):
            posts.append(req)
            return httpx.Response(201, json={})

        db = sqlite3.connect(":memory:")
        with (
            httpx.Client(base_url="https://e.org", transport=httpx.MockTransport(handle)) as api,
            patch.dict(os.environ, BOT_LOGIN="app[bot]"),
            patch("garmrr.client.github.threads.ask", side_effect=[*answers] * 2) as self.ask,
        ):
            for _ in range(2):
                asyncio.run(threads.answer(api, db, "/r/pulls/1", pr, publish, comments))
        self.answered = [r[0] for r in db.execute("select id from answered")]
        db.close()
        return posts

    def test_trusted_reply(self):
        posts = self.run_chat(self.thread(({"login": "dev"}, "MEMBER", "Why?")))
        self.assertEqual([p.url.path for p in posts], ["/r/pulls/1/comments/1/replies"])
        self.assertEqual(json.loads(posts[0].content), {"body": "It returns None."})
        sent = self.ask.call_args.args[0]
        self.assertEqual((sent["question"], sent["diff_hunk"]), ("Why?", "@@ x"))
        self.assertEqual([m["role"] for m in sent["thread"]], ["reviewer", "user"])
        self.assertEqual(self.ask.call_count, 1)

    def test_ignored(self):
        dev, bot = {"login": "dev"}, {"login": "app[bot]"}
        for replies in [
            [({"login": "x"}, "NONE", "Why?")],
            [(dev, "OWNER", "Why?"), (bot, "NONE", "Because.")],
            [(dev, "OWNER", "False positive.")],
            [({"login": "ci[bot]", "type": "Bot"}, "MEMBER", "Why?")],
        ]:
            with self.subTest(replies=replies):
                self.assertEqual(self.run_chat(self.thread(*replies)), [])
                self.assertEqual(self.ask.call_count, 0)

    def test_dry_run(self):
        posts = self.run_chat(self.thread(({"login": "d"}, "OWNER", "Why?")), False)
        self.assertEqual((posts, self.answered, self.ask.call_count), ([], [2], 1))

    def test_unsafe_answer(self):
        posts = self.run_chat(
            self.thread(({"login": "d"}, "OWNER", "Why?")),
            answers=({"answer": "See https://x"},),
        )
        self.assertEqual(json.loads(posts[0].content)["body"], threads.FALLBACK)

    def test_limit_and_errors(self):
        reply = ({"login": "d"}, "OWNER", "Why?")
        comments = [c for r in (1, 10, 20, 30) for c in self.thread(reply, root=r)]
        answers = (httpx.ConnectError("down"), {"answer": "A"}, {"answer": "B"})
        posts = self.run_chat(comments, answers=answers)
        self.assertEqual(self.answered, [11, 21, 31])
        self.assertEqual(len(posts), 3)

    def test_agent_answer(self):
        with patch("garmrr.harness.orchestrator.run", return_value="  It was wrong.  ") as run:
            result = TestClient(service.app).post(
                "/answer", json=dict(question="Why?", thread=[{}] * 9, title="t")
            )
        self.assertEqual(result.json(), {"answer": "It was wrong."})
        self.assertEqual(len(run.call_args.args[2]["thread"]), 8)
        self.assertNotIn("findings", run.call_args.args[1])


def encode(content):
    return {
        "content": base64.b64encode(content).decode(),
        "size": len(content),
        "type": "file",
        "encoding": "base64",
    }


def load(config):
    from garmrr.config import settings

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
        }
        self.assertEqual(load(good), good)
        self.assertEqual(load(dict(good, max_comments=5)), good)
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
            {"other": 1},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                load(bad)

    def test_path_rules(self):
        from garmrr.config import batch_rules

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
        from garmrr.config import guidance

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

    def test_commands(self):
        from garmrr.config import commands

        said = lambda *bodies, who="OWNER": [
            dict(id=i, body=b, author_association=who) for i, b in enumerate(bodies, 1)
        ]
        self.assertEqual(commands(said("/garmrr review ")), (1, False, False, []))
        self.assertEqual(commands(said("/garmrr full", "x")), (1, True, False, []))
        self.assertEqual(
            commands(said("/garmrr pause", "/garmrr full", "/garmrr resume")),
            (2, True, False, []),
        )
        self.assertEqual(
            commands(said("/garmrr", "/garmrr pause", "/garmrr help")),
            (1, False, True, [3]),
        )
        self.assertEqual(
            commands(said("/garmrr", "/garmrr pause", who="CONTRIBUTOR")),
            (0, False, False, []),
        )
        self.assertEqual(commands(said("/garmrr x", "/garmrrx"))[0], 0)
        self.assertEqual(commands(said("/garmr full"))[:2], (1, True))

    def test_exclusions_and_budget(self):
        from garmrr.config import select

        batch, skipped, excluded = select(
            [
                dict(filename="gen/file", patch="x"),
                dict(filename="logo"),
                *[dict(filename=str(n), patch="x" * 30000) for n in range(5)],
            ],
            {"exclude": ["gen/*"]},
        )
        self.assertEqual((len(batch), skipped, excluded), (5, 1, 1))

    def test_config_and_context(self):
        import base64

        from garmrr.config import base_context, settings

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
        from garmrr.harness.orchestrator import changes

        _, anchors = changes(
            [
                dict(
                    filename="x",
                    patch="@@ -3,2 +3,2 @@\n-a\n b\n+c\n@@ -20 +20 @@\n-d\n+e",
                )
            ]
        )
        self.assertEqual(anchors, {("x", 4): 3, ("x", 20): 20})


class WebhookTests(unittest.TestCase):
    base = {"installation": {"id": 1}, "repository": {"full_name": "o/r"}}

    def post(self, event, payload, secret="s", sign="s"):
        body = json.dumps(payload).encode()
        digest = hmac.new(sign.encode(), body, hashlib.sha256).hexdigest()
        headers = {"X-GitHub-Event": event, "X-Hub-Signature-256": "sha256=" + digest}
        with (
            patch.dict(os.environ, WEBHOOK_SECRET=secret),
            patch("garmrr.service.webhook.enqueue") as enqueue,
        ):
            response = TestClient(webhook.app).post("/webhook", content=body, headers=headers)
        return response.status_code, [c.args[0] for c in enqueue.call_args_list]

    def test_signature(self):
        opened = dict(self.base, action="opened", pull_request={"number": 7})
        self.assertEqual(self.post("pull_request", opened), (202, [(1, "o/r", 7, "review")]))
        self.assertEqual(self.post("pull_request", opened, sign="x"), (401, []))
        self.assertEqual(self.post("ping", {"zen": "hi"}), (202, []))

    def test_route(self):
        route = webhook.route
        pr_event = lambda action: dict(self.base, action=action, pull_request={"number": 7})
        self.assertEqual(route("pull_request", pr_event("synchronize"))[3], "review")
        self.assertIsNone(route("pull_request", pr_event("closed")))
        self.assertIsNone(route("pull_request", dict(pr_event("opened"), installation=None)))
        comment = {"body": "/garmrr full", "author_association": "MEMBER", "user": {"type": "User"}}
        issue = dict(self.base, action="created", issue={"number": 7, "pull_request": {}}, comment=comment)
        self.assertEqual(route("issue_comment", issue), (1, "o/r", 7, "review"))
        outsider = dict(comment, author_association="NONE")
        self.assertIsNone(route("issue_comment", dict(issue, comment=outsider)))
        self.assertIsNone(route("issue_comment", dict(issue, issue={"number": 7})))
        chatter = dict(comment, body="why?", in_reply_to_id=3)
        reply = dict(self.base, action="created", pull_request={"number": 7}, comment=chatter)
        self.assertEqual(route("pull_request_review_comment", reply)[3], "chat")
        bot = dict(chatter, user={"type": "Bot"})
        self.assertIsNone(route("pull_request_review_comment", dict(reply, comment=bot)))
        self.assertIsNone(route("pull_request_review_comment", dict(reply, comment=comment)))

    def test_coalesce(self):
        job = (1, "o/r", 7, "review")
        import tempfile
        from garmrr.storage.database import connect
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,STATE_DB=folder+"/state.db"):
            webhook.enqueue(job)
            webhook.enqueue(job)
            with connect() as db:
                self.assertEqual(db.execute("select count(*) from jobs").fetchone()[0],1)

