import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evals.replay import write_tree
from garmrr.adapters.sandbox.shell import bounded
from garmrr.agent import review
from garmrr.agent.codebase import NO_CONTEXT
from garmrr.agent.prompts import REVIEW
from garmrr.agent.tools.prove import Fix, Proof, Prover, verdict
from garmrr.agent.tools.settle import Settler
from garmrr.models import presentation
from garmrr.models.diff import changes, patch_lines, touched
from garmrr.services import sandbox

BASE = {"cart.py": "def total(items):\n    if not items:\n        return 0\n    return sum(items) / len(items)\n",
        "report.py": "from cart import total\n\ndef mean():\n    return total([])\n"}
HEAD = {**BASE, "cart.py": "def total(items):\n    return sum(items) / len(items)  # simpler\n"}
FILES = [{"filename": "cart.py", "patch": "@@ -1,4 +1,2 @@\n def total(items):\n-    if not items:\n-        return 0\n"
                                          "-    return sum(items) / len(items)\n+    return sum(items) / len(items)  # simpler"}]
FINDING = dict(path="cart.py", line=2, side="base", severity="high", happens="ordinary", title="An empty cart crashes the report",
               explanation="mean() passes an empty list, so total() now divides by zero.", fix="Restore the empty check.",
               evidence=[dict(path="report.py", revision="head", line=4, code="return total([])")])
TEST = dict(command="python3 -c 'from cart import total; assert total([]) == 0'")


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, tree in (("head", HEAD), ("base", BASE)):
            write_tree(self.root / ("r/" + name), tree)
        self.enterContext(patch.dict(os.environ, SNAPSHOT_ROOT=str(self.root)))

    async def shell(self, command):
        """Run the real wrapper against the two trees, as a sandbox would."""
        done = await asyncio.to_thread(subprocess.run, bounded(command, 10), cwd=self.root / "r/head", capture_output=True)
        return done.stdout.decode()

    async def run_agent(self, script, shell=True, snapshot=True, pr=None, sandbox=None):
        """script(tools) plays the model, calling the same tools it would."""
        async def live(model, system, data, tools, limits, **runtime):
            self.data, self.limits = data, limits
            self.names = [t.name for t in tools]

            async def call(name, **args):
                return await next(t for t in tools if t.name == name).execute(sink=None, args=args)

            await script(call)
            return {"output_text": "Simplifies total.", "tool_calls": [], "usage": {}}

        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def opened(repository):
            yield self.shell if shell else None

        payload = dict(title="Simplify", **(pr or {}))
        if snapshot:
            payload["snapshot"] = {"head": "r/head", "base": "r/base"}
        with patch("garmrr.adapters.symphony.live", live), patch("garmrr.agent.codebase.lazy_shell", opened):
            return await review("m:x", payload, FILES, sandbox)

    async def test_suggestions_for_proven_bugs_must_fix_them(self):
        finding = dict(FINDING, side="head", proof="p1")
        fixed = "    return sum(items) / len(items) if items else 0"

        async def script(call):
            await call("prove", **TEST)
            refused = await call("report", **finding, suggestion="    return sum(items) / len(items)")
            self.assertIn("still fails with your suggestion", refused)
            self.assertIn("ZeroDivisionError", refused)
            self.assertIn("still fails", await call("report", **finding, suggestion="return broken("))
            self.assertEqual(await call("report", **finding, suggestion=fixed), "accepted")

        comment, = (await self.run_agent(script))["comments"]
        self.assertTrue(comment["tested"])
        self.assertTrue(comment["body"].index(f"```suggestion\n{fixed}\n```") < comment["body"].index("<details>"))
        self.assertEqual((self.root / "r/head/cart.py").read_text(), HEAD["cart.py"])

    async def test_fix_replaces_exactly_the_given_lines(self):
        (self.root / "r/head/run.sh").write_text("one\ntwo\nthree")
        (self.root / "r/head/run.sh").chmod(0o755)
        prover = Prover(self.shell)
        for first, last, content, expected in (
            (1, 1, "1", "1,two,three"), (2, 3, "2\n3", "one,2,3"), (2, 2, "", "one,three"), (1, 3, "it's $x", "it's $x"),
        ):
            proof = Proof("", "test -x run.sh && paste -sd, run.sh", None, None)
            self.assertEqual(await prover.fixes(proof, Fix("run.sh", first, last, content)), (True, f"{expected}\n\nexit=0"))
        self.assertEqual(await prover.fixes(Proof("", "true", "run.sh", "x"), Fix("run.sh", 1, 1, "")), (None, ""))
        works, _ = await prover.fixes(Proof("", "true", None, None), Fix("no/such.py", 1, 1, ""))
        self.assertIsNone(works)

    async def test_a_fix_test_that_never_finished_is_inconclusive(self):
        for code, expected in ((0, True), (1, False), (124, None), (137, None), (125, None)):
            async def shell(command):
                return f"exit={code}"
            works, _ = await Prover(shell).fixes(Proof("", "true", None, None), Fix("a.py", 1, 1, "x"))
            self.assertIs(works, expected, code)

    async def test_reports_on_a_file_that_was_only_renamed(self):
        moved = [{"filename": "cart.py", "patch": "renamed from basket.py, content unchanged"}]

        async def script(call):
            self.assertIn("no changed lines", await call("report", **dict(FINDING, line=1), suggestion="x"))
            self.assertEqual(await call("report", **dict(FINDING, line=1)), "accepted")
            self.assertIn("already reported", await call("report", **dict(FINDING, line=2)))

        with patch(__name__ + ".FILES", moved):
            found, = (await self.run_agent(script))["comments"]
        self.assertEqual((found["path"], found["line"]), ("cart.py", None))
        self.assertEqual(set(presentation.inline(found)), {"path", "subject_type", "body"})
        self.assertIn("| `cart.py` |", presentation.table([found]))

    async def test_closes_an_earlier_finding_only_with_code_that_shows_the_fix(self):
        shown = dict(path="cart.py", revision="head", line=2, code="return sum(items) / len(items)  # simpler")
        said = []

        async def script(call):
            for id, evidence in (("f9", [shown]), ("f1", []), ("f1", [dict(shown, code="if not items:")]),
                                 ("f1", [dict(path="cart.py", revision="base", line=2, code="if not items:")]),
                                 ("f1", [shown]), ("f1", [shown])):
                said.append(await call("close_finding", id=id, outcome="fixed", evidence=evidence))

        found = dict(id="f1", path="cart.py", line=2, body="**Slow**", thread="T", comment=7, commit="old")
        result = await self.run_agent(script, pr=dict(open_findings=[found]))
        self.assertEqual([s.partition(":")[0] for s in said], ["refused"] * 4 + ["accepted", "refused"])
        self.assertEqual(result["closed"], {"f1": "fixed"})
        self.assertEqual(self.data["open_findings"], [dict(id="f1", path="cart.py", line=2, body="**Slow**")])
        await self.run_agent(lambda call: call("read_file", path="cart.py"))
        self.assertNotIn("close_finding", self.names)

    async def test_says_fixed_only_when_the_code_changed(self):
        cart = dict(path="cart.py", revision="head", line=2, code="return sum(items) / len(items)  # simpler")
        report = dict(path="report.py", revision="head", line=4, code="return total([])")
        here, there = [range(1, 3)], [range(40, 47)]
        for outcome, changed, evidence, finding, expected in (
            ("fixed", {"cart.py": here}, cart, {}, "accepted"),
            ("fixed", {"report.py": [range(4, 5)]}, report, {}, "accepted"),  # Fixed in a caller.
            ("fixed", {"cart.py": None}, cart, {}, "accepted"),  # Too large for GitHub to show.
            ("fixed", {"cart.py": []}, report, {}, "accepted"),  # The file is gone, so there is no line left to quote.
            ("fixed", None, cart, {}, "accepted"),  # GitHub could not say, as after a rebase.
            ("fixed", {"cart.py": there}, cart, {}, "has not changed"),  # Another part of the same file.
            ("fixed", {"tests/test_cart.py": here}, cart, {}, "a new test fixes nothing"),
            ("fixed", {}, cart, {}, "has not changed"),
            ("mistaken", {}, cart, {}, "accepted"),
            ("mistaken", {"cart.py": here}, cart, dict(proven=True), "a test reproduced this bug"),
            ("wrong", {"cart.py": here}, cart, {}, "outcome must be"),
        ):
            with self.subTest(outcome, changed=changed):
                async def script(call):
                    self.assertIn(expected, await call("close_finding", id="f1", outcome=outcome, evidence=[evidence]))

                found = dict(id="f1", path="cart.py", line=2, body="**Slow**", changed=changed, **finding)
                result = await self.run_agent(script, pr=dict(open_findings=[found]))
                self.assertEqual(result["closed"], {"f1": outcome} if expected == "accepted" else {})

    def test_touched_lines(self):
        for patch_text, expected in (
            # A real push that was wrongly taken for the fix of a bug about line 302 of this file.
            ("@@ -203,6 +203,7 @@ class CodingAgentApp(\n         self._opening = False\n+        self._editing_input = False",
             [range(203, 210)]),
            ("@@ -5,7 +5,6 @@\n a\n-b\n@@ -20 +19 @@\n-c\n+d", [range(5, 11), range(19, 20)]),
            ("@@ -1,2 +0,0 @@\n-a\n-b", []),
            (None, None),
        ):
            self.assertEqual(touched(patch_text), expected)

    async def test_a_fix_in_a_test_file_closes_a_finding_about_that_file(self):
        async def cite(*where):
            return {1: "assert total([]) == 0"}

        path = "tests/test_cart.py"
        settler = Settler([dict(id="f1", path=path, changed={path: [range(1, 2)]})], cite)
        shown = dict(path=path, revision="head", line=1, code="assert total([]) == 0")
        self.assertEqual(await settler.close_finding("f1", "fixed", [shown]), "accepted")

    async def test_writes_the_review_in_a_form_of_its_own(self):
        text = "An empty cart now fails:\n\n```python\ntotal([])  # ZeroDivisionError\n```"

        async def script(call):
            for bad, why in (({}, "write 1 to"), (dict(review="x" * 3001), "write 1 to"), (dict(review="```\nx"), "close the code"),
                             (dict(review="<details>x"), "use background"),
                             (dict(review="x", background="```\ny"), "close the code")):
                self.assertIn(why, await call("write_review", **bad))
            self.assertEqual(await call("write_review", review="First try"), "accepted")
            self.assertEqual(await call("write_review", review=text, background="- Old, ask @ops"), "accepted")

        self.assertEqual((await self.run_agent(script))["review"],
                         f"{text}\n\n<details><summary>Background</summary>\n\n- Old, ask `@ops`\n\n</details>")

    def test_the_skill_reaches_the_agent_without_its_header(self):
        self.assertIn("You decide what this review looks like", REVIEW)
        self.assertNotIn("name: write-review", REVIEW)

    async def test_proves_and_reports_a_removed_check(self):
        async def script(call):
            self.assertIn("report.py", await call("find_callers", symbol="total"))
            proof = await call("prove", **TEST)
            self.assertTrue(proof.startswith("proof id p1. proven"), proof)
            self.assertIn("ZeroDivisionError", proof)
            self.assertEqual(await call("report", **FINDING, proof="p1"), "accepted")

        result = await self.run_agent(script)
        comment, = result["comments"]
        self.assertEqual((comment["path"], comment["line"], comment["side"], comment["proven"]), ("cart.py", 2, "LEFT", True))
        self.assertTrue(comment["body"].startswith("**An empty cart crashes the report**\n\nmean() passes an empty list"))
        self.assertIn("passes on the base branch and fails on this pull request.\n\n```\npython3 -c", comment["body"])
        self.assertEqual(result["summary"], "Simplifies total.")
        self.assertEqual(result["coverage"]["proofs"], 1)
        self.assertEqual(self.names[-3:], ["prove", "report", "write_review"])
        self.assertFalse((self.root / "r/head/test.py").exists())

    async def test_refusals_explain_themselves_and_can_be_corrected(self):
        async def script(call):
            for change, reason in (
                (dict(proof="p9"), "proof 'p9' does not exist"),
                (dict(line=9), "cart.py:9 is not a changed line"),
                (dict(side="head", line=1), "cart.py:1 is not a changed line"),
                (dict(evidence=[]), "cite at least one line"),
                (dict(evidence=[dict(FINDING["evidence"][0], code="return total(None)")]), "It reads: return total([])"),
                (dict(evidence=[dict(FINDING["evidence"][0], path="gone.py")]), "does not contain that code"),
                (dict(title=""), "title must be"),
                (dict(happens="often"), "happens must be"),
                (dict(happens="rare"), "a rare bug is medium"),
                (dict(suggestion="x"), "suggestion may only replace"),
                (dict(start_line=1), "start_line must be"),
            ):
                self.assertIn(reason, await call("report", **{**FINDING, **change}))
            self.assertIn("refused: malformed", await call("report", path="cart.py", evidence=FINDING["evidence"]))
            self.assertEqual(await call(
                "report", **FINDING, start_line=FINDING["line"], proof="", suggestion=""), "accepted")
            self.assertEqual(await call("report", **dict(FINDING, line=3)), "refused: already reported")

        result = await self.run_agent(script, shell=False)
        self.assertEqual(len(result["comments"]), 1)
        self.assertFalse(result["comments"][0]["proven"])
        self.assertNotIn("suggestion", result["comments"][0]["body"])
        self.assertEqual(len(result["rejected"]), 13)
        self.assertNotIn("prove", self.names)

    async def test_real_symphony_loop_drives_the_tools(self):
        """Only the model provider is fake. A refused report comes back to the model, which corrects it."""
        from core_ai import ModelRegistry
        from core_ai.types import StreamEvent

        seen, hang = [], None
        script = [
            ("read_file", dict(path="cart.py")),
            ("prove", TEST),
            ("report", dict(FINDING, line=9, proof="p1")),
            ("report", dict(FINDING, proof="p1")),
        ]

        class Provider:
            async def stream(self, model, messages, tools=None, **options):
                step = len(seen)
                if step == hang:
                    await asyncio.sleep(30)
                seen.append(json.dumps([m.model_dump(mode="json") for m in messages]))
                if step < len(script):
                    name, args = script[step]
                    yield StreamEvent(type="toolcall_start", tool_call_id=f"c{step}", tool_name=name)
                    yield StreamEvent(type="toolcall_delta", tool_call_id=f"c{step}", delta=json.dumps(args))
                else:
                    yield StreamEvent(type="text_delta", delta="Simplifies total.")
                yield StreamEvent(type="done")

            async def aclose(self):
                pass

        registry = ModelRegistry()
        registry.register("fake", Provider())
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def opened(repository):
            yield self.shell

        payload = dict(title="Simplify", snapshot={"head": "r/head", "base": "r/base"})
        with patch("core_ai.build_default_registry", return_value=registry), \
                patch("garmrr.agent.codebase.lazy_shell", opened), patch.dict(os.environ, SESSION_DIR=str(self.root / "s")):
            result = await review("fake:x", payload, FILES)
        self.assertEqual(len(seen), 5)
        self.assertIn("proof id p1", seen[2])
        self.assertIn("refused: cart.py:9 is not a changed line", seen[3])
        self.assertEqual([c["line"] for c in result["comments"]], [2])
        self.assertIsNone(result["stopped"])
        self.assertEqual((result["summary"], result["coverage"]["tool_calls"]), ("Simplifies total.", 4))
        # The model hangs after its report was accepted. The finding survives the time limit.
        seen.clear()
        hang = 4
        with patch("core_ai.build_default_registry", return_value=registry), \
                patch("garmrr.agent.codebase.lazy_shell", opened):
            result = await review("fake:x", payload, FILES, seconds=4)
        self.assertEqual([c["line"] for c in result["comments"]], [2])
        self.assertEqual((result["stopped"], result["summary"]),
                         ("max_runtime_seconds", "Stopped at max_runtime_seconds before finishing."))

    async def test_moved_findings_are_not_repeated(self):
        prior = [dict(path="cart.py", line=80, body="**An empty cart crashes the report**\n\nOlder wording")]

        async def script(call):
            self.assertEqual(await call("report", **FINDING), "refused: already reported")

        self.assertEqual((await self.run_agent(script, pr=dict(prior=prior)))["comments"], [])
        self.assertEqual(self.data["already_reported"], prior)

    async def test_severity_floor_and_order(self):
        async def script(call):
            for n, severity in enumerate(("medium", "high")):
                last = await call("report", **dict(FINDING, title=severity, severity=severity))
            return last

        both = await self.run_agent(script)
        self.assertEqual([c["severity"] for c in both["comments"]], ["high", "medium"])
        strict = await self.run_agent(script, pr=dict(min_severity="high"))
        self.assertEqual([c["severity"] for c in strict["comments"]], ["high"])

    async def test_a_rare_bug_is_high_only_when_reproduced(self):
        async def script(call):
            await call("prove", **TEST)
            self.assertIn("medium unless", await call("report", **dict(FINDING, happens="rare")))
            self.assertEqual(await call("report", **dict(FINDING, happens="rare", proof="p1")), "accepted")
            self.assertEqual(await call("report", **dict(FINDING, happens="rare", severity="medium", title="Slow")), "accepted")

        self.assertEqual([c["severity"] for c in (await self.run_agent(script))["comments"]], ["high", "medium"])

    async def test_diff_only_evidence_must_be_in_the_diff(self):
        async def script(call):
            self.assertEqual(self.names, ["report", "write_review"])
            self.assertIn("does not contain", await call("report", **FINDING))
            seen = [dict(path="cart.py", revision="base", line=2, code="if not items:")]
            self.assertEqual(await call("report", **dict(FINDING, evidence=seen)), "accepted")

        result = await self.run_agent(script, snapshot=False)
        self.assertEqual(result["coverage"]["mode"], "diff")
        self.assertNotIn("warning", result["coverage"])

    async def test_unavailable_sandbox_falls_back_to_the_diff(self):
        async def script(call):
            self.assertEqual(self.names, ["report", "write_review"])

        with patch.object(sandbox, "create_sprite", side_effect=RuntimeError("no sprite")):
            async with sandbox.Sandbox("o/r", "a" * 40, "b" * 40) as box:
                result = await self.run_agent(script, snapshot=False, sandbox=box)
        self.assertEqual(result["coverage"]["warning"], NO_CONTEXT)

    async def test_call_budget_never_blocks_reporting(self):
        async def script(call):
            await call("read_file", path="cart.py")
            self.assertIn("budget", await call("read_file", path="cart.py"))
            self.assertEqual(await call("report", **FINDING), "accepted")

        config = self.root / "runs.yaml"
        config.write_text("stages: {review: {max_tool_calls: 1}}")
        with patch.dict(os.environ, GARMRR_RUN_CONFIG=str(config)):
            self.assertEqual(len((await self.run_agent(script))["comments"]), 1)
        self.assertNotIn("max_tool_calls", self.limits)

    async def test_prove_rejects_what_it_cannot_show(self):
        prover = Prover(self.shell)
        for command, reason in (
            ("true", "not reproduced"), ("false", "fails on both versions"), ("no-such-command", "command not found"),
        ):
            self.assertIn(reason, await prover.prove(command))
        self.assertIn("error", await prover.prove("true", path="../x", content=""))
        self.assertIn("error", await prover.prove("true", path="x"))
        self.assertEqual(prover.proofs, {})
        written = await prover.prove("python3 checks/t.py", "checks/t.py", "import sys; sys.path[:0] = ['.']\nfrom cart import total\ntotal([])\n")
        self.assertIn("proof id p1", written)
        self.assertIn("from cart import total", prover.proofs["p1"].text)
        self.assertFalse((self.root / "r/head/checks").exists())

    def test_verdicts(self):
        self.assertTrue(verdict([1, 1], [0, 0])[0])
        for head, base in (([1, 0], [0, 0]), ([1, 1], [0, 1]), ([124, 124], [0, 0]), ([None, None], [0, 0]),
                           ([1, 1], [1, 1]), ([0, 0], [1, 1]), ([125, 125], [0, 0])):
            self.assertFalse(verdict(head, base)[0], (head, base))

    def test_patches_number_both_sides(self):
        patches, _ = changes(FILES)
        lines = patch_lines(patches)
        self.assertEqual(lines["cart.py", "base", 3], "        return 0")
        self.assertEqual(lines["cart.py", "head", 2], HEAD["cart.py"].splitlines()[1])
        self.assertIn("rejected_feedback", json.dumps(__import__("garmrr.agent.prompts", fromlist=["x"]).REVIEW))


if __name__ == "__main__":
    unittest.main()
