import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_harness import HarnessConfig
from pydantic import ValidationError

from garmrr.config import select
from garmrr.review.investigation import check_plan
from garmrr.settings import RunPolicy, policy
from garmrr.tools.repository import RepoTools


class RunPolicyTests(unittest.TestCase):
    def test_no_implicit_harness_limits(self):
        for stage in ("plan", "investigate", "verify", "ask"):
            cfg = HarnessConfig(**policy().limits(stage))
            self.assertIsNone(cfg.max_turns)
            self.assertIsNone(cfg.max_runtime_seconds)
            self.assertIsNone(cfg.max_tool_calls)
            self.assertIsNone(cfg.max_tokens)
        self.assertIsNone(policy().agent_read_timeout)

    def test_overrides_and_explicit_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "operator.yaml"
            path.write_text("""
defaults: {max_turns: 21, max_tokens: 80000}
stages:
  verify: {max_turns: null, max_tool_calls: 60}
worker: {patch_chars: 4, batches: 1}
""")
            with patch.dict(os.environ, GARMRR_RUN_CONFIG=str(path)):
                self.assertEqual(policy().limits("plan")["max_turns"], 21)
                verify = HarnessConfig(**policy().limits("verify"))
                self.assertIsNone(verify.max_turns)
                self.assertEqual(verify.max_tool_calls, 60)
                self.assertEqual(verify.max_tokens, 80000)
                files = [dict(filename="one", patch="abcde"), dict(filename="two", patch="xx")]
                batches, skipped, _ = select(files, {})
                self.assertEqual(batches, [[files[0]]])
                self.assertEqual(skipped, 1)

    def test_invalid_operator_settings(self):
        for data in ({"defaults": {"max_turns": 0}}, {"stages": {"typo": {}}},
                     {"worker": {"batches": True}}, {"max_tuns": 5}):
            with self.assertRaises(ValidationError):
                RunPolicy.model_validate(data)

    def test_more_than_eight_risks_and_forty_calls(self):
        risks = [dict(hypothesis=str(n), hunks=["a:1"], focus="api") for n in range(15)]
        self.assertEqual(check_plan({"intent": "Change", "risks": risks})["risks"], risks)
        with tempfile.TemporaryDirectory() as tmp:
            tools = RepoTools(tmp)
            for _ in range(50):
                self.assertEqual(tools.run("fixture", {}, lambda paths: "x" * 3000), "x" * 3000)
