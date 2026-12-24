import asyncio
import io
import os
import sqlite3
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import httpx

from garmrr.agent import prompts, review
from garmrr.adapters.github import auth as app
from garmrr.repositories.reviews import Reviews
from garmrr.services import pull_request
from garmrr.services.feedback import learn

BOT = {"login": "app[bot]"}
files = [{"filename": "a.py", "patch": "@@ -4,2 +4,2 @@\n x\n-y\n+z"}]
pr = {"base": {"sha": "base"}, "title": "t", "draft": False, "author_association": "OWNER", "state": "open", "head": {"sha": "abc"}}
comments = [
    dict(id=10, user=BOT, path="a.py", body="**High** · Null deref\n\n```suggestion\nx = 1\n```"),
    dict(id=11, user=BOT, path="a.py", body="**Medium** · Leaks handle"),
    dict(id=12, user=BOT, path="b.py", body="**Medium** · Self liked"),
    dict(id=13, user=BOT, path="b.py", body="**Medium** · Race"),
    dict(id=14, user=BOT, path="b.py", body="**Medium** · Off by one"),
    dict(id=20, in_reply_to_id=13, author_association="MEMBER", body="False positive, it is locked"),
    dict(id=21, in_reply_to_id=14, author_association="NONE", body="not an issue"),
]
reactions = {
    10: [{"content": "+1", "user": {"login": "a"}}, {"content": "-1", "user": {"login": "b"}}],
    11: [{"content": "heart", "user": {"login": "a"}}],
    12: [{"content": "+1", "user": BOT}, {"content": "-1", "user": BOT}],
}


def github(broken=False, posts=None):
    def handle(req):
        path = req.url.path
        if path == "/graphql":  # A read, even though it is a POST.
            return httpx.Response(404)
        if req.method == "POST":
            posts.append(req)
            return httpx.Response(201, json={})
        if path == "/repos/o/r/pulls/1/comments":
            return httpx.Response(500) if broken else httpx.Response(200, json=comments)
        if path.endswith("/reactions"):
            return httpx.Response(200, json=reactions.get(int(path.split("/")[-2]), []))
        if path.endswith("/comments") or path.endswith("/reviews"):
            return httpx.Response(200, json=[])
        if "/contents/" in path:
            return httpx.Response(404)
        if path.endswith("/files"):
            return httpx.Response(200, json=files)
        return httpx.Response(200, json=pr)

    return httpx.Client(base_url="https://example.org", transport=httpx.MockTransport(handle))


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("create table done(id text primary key)")
        self.env = patch.dict(os.environ, BOT_LOGIN="app[bot]")
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.db.close()

    def test_harvest(self):
        with github() as api:
            rejected = learn(api, Reviews(self.db), "/repos/o/r", "/repos/o/r/pulls/1", app.pages)
        rows = self.db.execute("select * from feedback order by comment_id").fetchall()
        self.assertEqual(
            rows,
            [
                (10, "o/r", "a.py", "Null deref", "rejected"),
                (11, "o/r", "a.py", "Leaks handle", "accepted"),
                (13, "o/r", "b.py", "Race", "rejected"),
            ],
        )
        self.assertEqual(rejected, ["Race", "Null deref"])

    def test_dry_run_prints_what_it_would_post(self):
        finding = dict(path="a.py", line=1, side="RIGHT", severity="high", proven=False, body="Null deref")

        async def agent_review(model, pr, files, sandbox=None, seconds=None):
            return {"summary": "Change", "comments": [finding]}

        posts, out = [], io.StringIO()
        with github(False, posts) as api, patch("garmrr.agent.review", agent_review), redirect_stdout(out):
            asyncio.run(pull_request.process(api, Reviews(self.db), "/repos/o/r/pulls/1", pr, False))
        self.assertEqual(posts, [])
        self.assertIn('"line": 1, "severity": "high", "proven": false, "tested": null, "body": "Null deref"', out.getvalue())
        self.assertIn("Null deref", self.db.execute("SELECT report FROM runs").fetchone()[0])

    def run_process(self, broken=False):
        posts, sent = [], []

        async def agent_review(model, pr, files, sandbox=None, seconds=None):
            sent.append(pr)
            return {"summary": "Change", "comments": []}

        with github(broken, posts) as api, patch("garmrr.agent.review", agent_review):
            asyncio.run(pull_request.process(api, Reviews(self.db), "/repos/o/r/pulls/1", pr, True))
        return posts, sent

    def test_rejected_reach_agent(self):
        posts, sent = self.run_process()
        self.assertEqual(sent[0]["rejected"], ["Race", "Null deref"])
        self.assertEqual(len(posts), 1)

    def test_harvest_error_does_not_block(self):
        posts, sent = self.run_process(broken=True)
        self.assertEqual(sent[0]["rejected"], [])
        self.assertEqual(len(posts), 1)

    def test_agent_sees_rejected_feedback(self):
        record = {"model": "m:x", "output_text": "Change", "outcome": dict(comments=[], rejected=[], files_read=0, proofs=0)}
        with patch("garmrr.adapters.symphony.complete", return_value=record) as run:
            asyncio.run(review("m:x", dict(pr, rejected=["Race"]), files))
        self.assertEqual(run.call_args.args[2]["rejected_feedback"], ["Race"])
        self.assertIn("rejected_feedback", prompts.REVIEW)
