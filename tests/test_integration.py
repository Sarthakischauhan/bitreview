import json
import tempfile
import unittest
from unittest.mock import patch

from garmrr.eval import replay

CASE = ["--case", "py-return-contract-caller"]


def tool(tools, name):
    return next(t for t in tools if t.name == name).func


async def investigator(model, system, data, tools, limits, *, skills=None, **runtime):
    """Stand-in model that drives the real repository tools like an investigator would."""
    calls = []

    def use(name, **args):
        calls.append({"name": name, "arguments": args})
        return tool(tools, name)(**args)

    if not tools and "plan" not in data and "candidates" not in data:
        if "Identify changed behavior" in system:
            output = {"summary": "find_rate returns a tuple", "findings": []}
        else:
            output = {
                "intent": "Return currency with the tax rate",
                "changed_symbols": [{"path": "billing/rates.py", "name": "find_rate", "kind": "function", "change": "returns a tuple"}],
                "invariants": [],
                "risks": [{"hypothesis": "Callers multiply the result as a float", "hunks": ["billing/rates.py:11"], "focus": "regression"}],
            }
    elif "candidates" not in data:
        callers = use("find_callers", symbol="find_rate")
        assert "billing/invoice.py" in callers, callers
        assert "invoice_total" in callers, callers
        text = use("read_file", path="billing/invoice.py")
        assert "find_rate(country)" in text
        tests = use("find_related_tests", path="billing/invoice.py")
        assert "tests/test_invoice.py" in tests, tests
        output = {"candidates": [{
            "path": "billing/rates.py", "line": 11, "severity": "high",
            "root_cause": "find_rate now returns a tuple that invoice_total multiplies",
            "trigger": "invoice_total calls find_rate", "expected": "a float rate",
            "actual": "a (rate, currency) tuple, raising TypeError", "impact": "Invoices fail.",
            "fix": "Return the rate alone and add a separate currency lookup.",
            "evidence": [{"path": "billing/invoice.py", "revision": "head", "line": 1, "why": "multiplies the result"}],
        }], "investigated": [{"hypothesis": "Callers multiply the result", "outcome": "supported"}]}
    else:
        base = use("read_base_version", path="billing/rates.py")
        assert "return rate" in base or "RATES" in base, base
        use("read_file", path="billing/invoice.py")
        output = {"verdicts": [{"index": 0, "verdict": "supported", "reason": "Unchanged caller multiplies a tuple.",
                                "evidence": [{"path": "billing/invoice.py", "revision": "head", "line": 1, "why": "caller"}]}]}
    usage = {"prompt_tokens": 1000, "completion_tokens": 200, "reasoning_tokens": 0, "total_tokens": 1200}
    return {"output_text": json.dumps(output), "tool_calls": calls, "usage": usage, "elapsed": 1.0}


class EndToEnd(unittest.TestCase):
    def run_mode(self, mode, folder):
        with patch("garmrr.harness.session.live", investigator):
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
        names = [c["name"] for c in case["tool_calls"]]
        self.assertIn("find_callers", names)
        self.assertIn("read_base_version", names)
        self.assertEqual([c["mode"] for c in case["coverage"]], ["tools"])
