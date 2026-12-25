import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from evals import replay
from garmrr.services.batches import review_batch

CASE = ["--case", "py-return-contract-caller"]


async def investigator(model, system, data, tools, limits, **runtime):
    """Stand-in model that drives the real tools the way an agent would."""
    calls = []

    async def use(name, **args):
        calls.append({"name": name, "arguments": args})
        return await next(t for t in tools if t.name == name).execute(sink=None, args=args)

    if any(t.name == "find_callers" for t in tools):
        callers = await use("find_callers", symbol="find_rate")
        assert "billing/invoice.py" in callers and "invoice_total" in callers, callers
        text = await use("read_file", path="billing/invoice.py")
        row = next(r for r in text.splitlines() if "find_rate(country)" in r)
        assert "tests/test_invoice.py" in await use("find_related_tests", path="billing/invoice.py")
        await use("read_base_version", path="billing/rates.py")
        if any(t.name == "prove" for t in tools):
            await use("prove", command="python -m unittest discover -s tests")
        assert await use("report", path="billing/rates.py", line=11, severity="high", happens="ordinary", title="Every invoice now fails with a TypeError", explanation="invoice_total multiplies the result of find_rate, which is now a tuple.", fix="Return the rate alone and add a separate currency lookup.", evidence=[{"path": "billing/invoice.py", "revision": "head", "line": int(row.split(":")[1]),
                          "code": row.split(": ", 1)[1]}]) == "accepted"
    usage = {"prompt_tokens": 1000, "completion_tokens": 200, "reasoning_tokens": 0, "total_tokens": 1200}
    return {"output_text": "find_rate returns a tuple.", "tool_calls": calls, "usage": usage, "elapsed": 1.0}


class EndToEnd(unittest.TestCase):
    def run_mode(self, mode, folder):
        with patch("garmrr.adapters.symphony.live", investigator):
            return replay.main([*CASE, "--mode", mode, "--cassettes", f"{folder}/{mode}",
                                "--cassette-mode", "record", "--out", f"{folder}/{mode}.json"])

    def test_tools_find_cross_file_regression(self):
        with tempfile.TemporaryDirectory() as folder:
            diff = self.run_mode("diff", folder)
            tools = self.run_mode("tools", folder)
        self.assertEqual(diff["cases"][0]["grade"]["found"], [])
        case = tools["cases"][0]
        self.assertIsNone(case["error"])
        self.assertEqual(case["grade"]["found"], ["tuple-return"])
        self.assertIn("find_callers", [c["name"] for c in case["tool_calls"]])
        self.assertEqual([c["mode"] for c in case["coverage"]], ["tools"])


class ProofInDocker(unittest.IsolatedAsyncioTestCase):
    async def test_in_process_agent_runs_proofs_in_a_sandbox(self):
        case = json.loads(Path("evals/cases/py-return-contract-caller.json").read_text())

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"EXECUTION_BACKEND": "docker", "SNAPSHOT_ROOT": tmp}
        ), patch("garmrr.adapters.symphony.live", investigator), patch(
            "garmrr.adapters.sandbox.docker.docker", new_callable=AsyncMock, return_value="test result"
        ) as docker:
            payload = dict(case, snapshot=replay.snapshot(case, Path(tmp)), rules=[], guidance={},
                           min_severity="medium", base_context={})
            result = await review_batch(payload, replay.changed_files(*replay.trees(case)))
            self.assertEqual(result["session"]["model"], "openai:gpt-5.4-mini")
            self.assertEqual(len(result["comments"]), 1)
            commands = [call.args for call in docker.await_args_list]
            self.assertEqual([c[0] for c in commands], ["run", "exec", *["exec"] * 4, "rm"])
            self.assertIn("unittest discover", commands[2][-1])
