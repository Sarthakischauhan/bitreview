import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from core_harness.tools import Tool

from garmrr.harness import investigation
from garmrr.harness import orchestrator as reviewer
from garmrr.jobs import pipeline

NAMES = ["read_file", "search_code", "find_references", "find_callers",
         "read_base_version", "git_history", "find_related_tests"]
diff = [{"filename": "a.py", "patch": "@@ -1,1 +1,5 @@\n-a\n+b\n+c\n+d\n+e\n+f"}]
pr = {"title": "Return zero for empty input", "body": "Empty lists now return 0."}
plan = {
    "intent": "Return zero for empty input.",
    "changed_symbols": [{"path": "a.py", "name": "total", "kind": "function", "change": "returns 0"}],
    "invariants": [{"text": "total never returns None", "source": "documented", "evidence": "docstring"}],
    "risks": [{"hypothesis": "Callers treat 0 as missing", "hunks": ["a.py:1"], "focus": "regression"}],
}


def found(line=1, root="Zero is falsy in callers.", paths=("b.py",), severity="high"):
    return dict(
        path="a.py", line=line, severity=severity, root_cause=root,
        trigger="When the list is empty", actual="report() skips the row",
        expected="a zero row", impact="Totals vanish from exports.", fix="Compare with None.",
        evidence=[dict(path=p, revision="head", line=9, why="if not total") for p in paths],
    )


def verdict(index, kind="supported", **extra):
    return dict(index=index, verdict=kind, **{"reason": f"{kind} reason", "evidence": [], **extra})


class FakeTools:
    made = []

    def __init__(self, head, base, exclude=(), max_calls=40, max_bytes=120_000, history=None, output_bytes=None):
        self.head, self.base, self.exclude, self.max_calls = head, base, exclude, max_calls
        self.log, self.reads = [], set()
        FakeTools.made.append(self)

    def tools(self):
        return [Tool(name=n, description=n, parameters={"type": "object"}) for n in NAMES]


class Loop(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "snap-head").mkdir()
        (self.root / "snap-base").mkdir()
        fake = types.ModuleType("garmrr.harness.tools.repository")
        fake.RepoTools = FakeTools
        fake.resolve = lambda ref: self.root / ref if ref else None
        modules = patch.dict(sys.modules, {"garmrr.harness.tools.repository": fake})
        modules.start()
        self.addCleanup(modules.stop)
        FakeTools.made = []
        self.calls = []

    def review(self, script, reads=(), snapshot=True, **extra):
        """Run review with scripted stage outputs; tools 'read' the given paths."""
        script = {k: list(v) for k, v in script.items()}

        async def complete(model, system, data, tools=(), limits=None, stage="ask"):
            self.calls.append(dict(stage=stage, system=system, data=data, tools=list(tools), limits=limits))
            if tools:
                FakeTools.made[-1].reads |= set(reads)
                FakeTools.made[-1].log.append({"tool": "read_file"})
            out = script[stage].pop(0)
            text = out if isinstance(out, str) else json.dumps(out)
            return {"output_text": text, "tool_calls": [{"name": "read_file"}] if tools else [],
                    "usage": {}, "elapsed": 0}

        payload = dict(pr, **extra)
        if snapshot:
            default = {"head": "snap-head", "base": "snap-base", "history": None}
            payload["snapshot"] = default if snapshot is True else snapshot
            payload["exclude"] = ["secret/*"]
        with patch("garmrr.harness.session.complete", complete):
            return asyncio.run(reviewer.review("m", payload, diff))

    def stages(self):
        return [c["stage"] for c in self.calls]

    @patch.dict(os.environ, REVIEW_SPECIALISTS="2")
    def test_specialists_share_verifier_and_only_matching_prior_comments(self):
        risk = plan["risks"][0]
        split = dict(plan, risks=[risk, dict(risk, focus="api")])
        same = dict(path="a.py", line=1, body="Previously reported")
        report = self.review(
            {"plan": [split], "investigate": [{"candidates": [found()]}, {"candidates": []}],
             "verify": [{"verdicts": [dict(verdict(0), verdict="duplicate")]}]},
            reads={"b.py"}, prior=[same, dict(same, line=2)],
        )
        self.assertEqual(self.stages(), ["plan", "investigate", "investigate", "verify"])
        self.assertEqual(self.calls[-1]["data"]["prior"], [same])
        self.assertEqual(report["comments"], [])
        self.assertEqual(report["rejected"][0]["verdict"], "duplicate")

    def test_pipeline_publishes_supported_finding(self):
        report = self.review(
            {"plan": [plan], "investigate": [{"candidates": [found()], "investigated": [
                {"hypothesis": "Callers treat 0 as missing", "outcome": "supported by b.py"}]}],
             "verify": [{"verdicts": [verdict(0)]}]},
            reads={"b.py"},
        )
        body = ("**Zero is falsy in callers**\n\nWhen the list is empty, report() skips the row instead of a zero row. "
                "Totals vanish from exports.\n\nCompare with None.")
        legacy = "When the list is empty: report() skips the row instead of a zero row. Totals vanish from exports. Fix: Compare with None."
        self.assertEqual(report["comments"], [dict(path="a.py", line=1, side="RIGHT", severity="high",
                                                   body=body, legacy_body=legacy)])
        posted = dict(path="a.py", line=1, body="**High** · " + legacy, user={"login": "bot"})
        with patch.dict(os.environ, BOT_LOGIN="bot"), patch.object(pipeline, "pages", return_value=[posted]):
            self.assertEqual(pipeline.unseen(None, "/pr", report["comments"]), [])
        self.assertEqual(report["summary"], "Return zero for empty input.")
        self.assertEqual(report["coverage"], {"mode": "tools", "tool_calls": 2, "files_read": 1})
        self.assertEqual(report["investigated"][0]["outcome"], "supported by b.py")
        self.assertEqual(self.stages(), ["plan", "investigate", "verify"])
        self.assertEqual([len(c["tools"]) for c in self.calls], [0, 7, 7])
        self.assertIsNone(self.calls[1]["limits"]["max_tool_calls"])
        self.assertEqual([t.max_calls for t in FakeTools.made], [None, None])
        self.assertEqual(FakeTools.made[0].exclude, ("secret/*",))
        self.assertEqual(FakeTools.made[0].base, self.root / "snap-base")
        for call in self.calls:
            self.assertIn("untrusted", call["system"])
            sent = json.dumps(call["data"])
            self.assertNotIn(str(self.root), sent)
            self.assertNotIn("snap-head", sent)
            self.assertNotIn("secret/*", sent)
        self.assertNotIn("investigated", self.calls[2]["data"])
        self.assertEqual(self.calls[2]["data"]["plan"]["risks"][0]["focus"], "regression")

    def test_rejected_verdicts(self):
        candidates = [found(n, root=f"Cause {n}") for n in (1, 2, 3, 4)]
        report = self.review(
            {"plan": [plan], "investigate": [{"candidates": candidates, "investigated": []}],
             "verify": [{"verdicts": [verdict(0, "refuted"), verdict(1, "pre_existing"),
                                      verdict(2, "insufficient_evidence"), verdict(3, "maybe")]}]},
            reads={"b.py"},
        )
        self.assertEqual(report["comments"], [])
        self.assertEqual(
            [(r["line"], r["verdict"], r["reason"]) for r in report["rejected"]],
            [(1, "refuted", "refuted reason"), (2, "pre_existing", "pre_existing reason"),
             (3, "insufficient_evidence", "insufficient_evidence reason"),
             (4, "insufficient_evidence", "No verdict.")],
        )

    def test_all_five_supported_findings_reach_publication_policy(self):
        items = [found(n, root=f"Independent failure {n}") for n in range(1, 6)]
        report = self.review({"plan": [plan], "investigate": [{"candidates": items}],
                              "verify": [{"verdicts": [verdict(n) for n in range(5)]}]}, reads={"b.py"})
        self.assertEqual([c["line"] for c in report["comments"]], list(range(1, 6)))
        self.assertEqual((report["detected"], report["verified"]), (5, 5))

    def test_verifier_can_extend_an_explanatory_range(self):
        report = self.review({"plan": [plan], "investigate": [{"candidates": [found(4)]}],
                              "verify": [{"verdicts": [verdict(0, start_line=2)]}]}, reads={"b.py"})
        comment, = report["comments"]
        self.assertEqual((comment["start_line"], comment["line"], comment["start_side"]), (2, 4, "RIGHT"))

    def test_duplicates_merge_by_root_cause(self):
        weak = found(1, root="Zero is falsy in callers.")
        strong = found(2, root="zero is FALSY in callers", paths=("b.py", "c.py"))
        medium = found(3, root="Another cause", severity="medium", paths=("b.py", "c.py", "t.py"))
        report = self.review(
            {"plan": [plan], "investigate": [{"candidates": [weak, strong, medium]}],
             "verify": [{"verdicts": [verdict(0), verdict(1), verdict(2)]}]},
            reads={"b.py", "c.py", "t.py"},
        )
        self.assertEqual([(c["line"], c["severity"]) for c in report["comments"]],
                         [(2, "high"), (3, "medium")])
        self.assertEqual(report["rejected"], [dict(path="a.py", line=1, verdict="duplicate",
                                                   reason="Same root cause as another finding.")])

    def test_evidence_must_come_from_reads(self):
        unread = found(1, paths=("c.py",))
        mixed = found(2, root="Other", paths=("b.py", "c.py"))
        off_diff = dict(found(1), line=9)
        report = self.review(
            {"plan": [plan], "investigate": [{"candidates": [unread, mixed, off_diff]}],
             "verify": [{"verdicts": [verdict(0, evidence=[
                 dict(path="z.py", revision="base", line=1, why="unread")])]}]},
            reads={"b.py"},
        )
        self.assertEqual([(r["line"], r["verdict"]) for r in report["rejected"]],
                         [(1, "insufficient_evidence"), (9, "invalid")])
        sent = self.calls[2]["data"]["candidates"]
        self.assertEqual([[e["path"] for e in c["evidence"]] for c in sent], [["b.py"]])
        self.assertEqual([c["line"] for c in report["comments"]], [2])
        self.review({"plan": [plan], "investigate": [{"candidates": [unread]}]}, reads={"b.py"})
        self.assertEqual(self.stages()[-2:], ["plan", "investigate"])

    def test_replayed_sessions_use_recorded_reads(self):
        tools = FakeTools(None, None)
        record = {"tool_calls": [{"name": "read_file", "arguments": {"path": "b.py"}},
                                 {"name": "search_code", "arguments": '{"query": "x"}'}]}
        self.assertEqual(investigation.read_paths(tools, record), {"b.py"})
        tools.log.append({}), tools.reads.add("c.py")
        self.assertEqual(investigation.read_paths(tools, record), {"c.py"})

    def test_invalid_plan_falls_back_to_diff(self):
        script = {"plan": ["not json"], "ask": [
            {"summary": "Change", "findings": [{"path": "a.py", "line": 2, "body": "Bad"}]},
            {"findings": [{"path": "a.py", "line": 2, "body": "Bad"}]}]}
        report = self.review(script)
        self.assertEqual(self.stages(), ["plan", "ask", "ask"])
        self.assertEqual(report["coverage"], {"mode": "diff", "warning": reviewer.NO_CONTEXT})
        self.assertEqual(report["comments"][0]["body"], "Bad")

    def test_no_snapshot_uses_diff_only(self):
        script = {"ask": [{"summary": "Change", "findings": []}]}
        report = self.review(script, snapshot=False)
        self.assertEqual(report, {"summary": "Change", "comments": [], "detected": 0, "verified": 0, "suppressed": [], "rejected": [],
                                  "coverage": {"mode": "diff"}})
        self.assertEqual(self.stages(), ["ask"])
        self.assertEqual(FakeTools.made, [])
        gone = self.review(script, snapshot={"head": "gone"})
        self.assertEqual(gone["coverage"]["warning"], reviewer.NO_CONTEXT)
        self.assertEqual(self.stages(), ["ask", "ask"])
        with patch.dict(sys.modules, {"garmrr.harness.tools.repository": None}):
            self.assertIsNone(reviewer.repository({"snapshot": {"head": "snap-head"}}))

    def test_cancelled_review_finishes_without_publication_or_retry(self):
        current = dict(pr, draft=False, state="open", head={"sha": "abc"}, base={"sha": "b"})

        def handle(req):
            self.assertEqual(req.method, "GET")
            if req.url.path.endswith(("/comments", "/reviews")):
                return httpx.Response(200, json=[])
            if req.url.path.endswith("/files"):
                return httpx.Response(200, json=diff)
            return httpx.Response(404)

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table done(id text primary key)")
        with (
            httpx.Client(base_url="https://example.org", transport=httpx.MockTransport(handle)) as api,
            patch.dict(os.environ, BOT_LOGIN="app[bot]", REPO_TOOLS="false"),
            patch("httpx.AsyncClient.post", return_value=httpx.Response(409)),
        ):
            asyncio.run(pipeline.process(api, db, "/pulls/1", current, True))
        self.assertEqual(db.execute("select status from runs").fetchone(), ("cancelled",))
        self.assertIsNone(db.execute("select id from done").fetchone())

    def test_worker_appends_warning(self):
        posts = []

        def handle(req):
            if req.method == "POST":
                posts.append(json.loads(req.content))
                return httpx.Response(201, json={})
            if req.url.path.endswith(("/comments", "/reviews")):
                return httpx.Response(200, json=[])
            if "/contents/" in req.url.path:
                return httpx.Response(404)
            if req.url.path.endswith("/files"):
                return httpx.Response(200, json=diff)
            return httpx.Response(200, json=current)

        current = dict(pr, draft=False, state="open", head={"sha": "abc"}, base={"sha": "b"})
        report = {"summary": "Change", "comments": [],
                  "coverage": {"mode": "diff", "warning": reviewer.NO_CONTEXT}}
        db = sqlite3.connect(":memory:")
        db.execute("create table done(id text primary key)")
        with (
            httpx.Client(base_url="https://example.org", transport=httpx.MockTransport(handle)) as api,
            patch.dict(os.environ, BOT_LOGIN="app[bot]"),
            patch("garmrr.jobs.pipeline.review", return_value=report),
        ):
            asyncio.run(pipeline.process(api, db, "/pulls/1", current, True))
        db.close()
        self.assertIn("findings shown · " + reviewer.NO_CONTEXT, posts[0]["body"])


if __name__ == "__main__":
    unittest.main()
