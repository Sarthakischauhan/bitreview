import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_harness import HarnessConfig
from pydantic import ValidationError

from garmrr.config import select
from garmrr.harness.investigation import check_plan
from garmrr.settings import RunPolicy, policy
from garmrr.harness.tools.repository import RepoTools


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


class ModelRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_stage_routing_and_effort(self):
        from garmrr.harness import session
        from garmrr.settings import Settings

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs.yaml"
            path.write_text("""
defaults: {provider: anthropic, model: example, reasoning_effort: medium}
stages:
  verify: {provider: openai, model: gpt-5.4-mini, reasoning_effort: high}
  ask: {reasoning_effort: null}
""")
            with patch.dict(os.environ, {"GARMRR_RUN_CONFIG": str(path), "OPENAI_API_KEY": "fixture"}, clear=True):
                cfg = Settings.load()
                self.assertEqual(cfg.model, "anthropic:example")
                self.assertEqual(policy().effort("plan"), "medium")
                self.assertIsNone(policy().effort("ask"))
                with patch("core_harness.CoreHarness") as harness:
                    from unittest.mock import AsyncMock, MagicMock
                    harness.return_value.run = AsyncMock(return_value=MagicMock())
                    await session.complete(cfg.model, "test", {}, stage="verify")
                    self.assertEqual(harness.call_args.kwargs["model_id"], "openai:gpt-5.4-mini")
                    self.assertEqual(harness.call_args.kwargs["reasoning_effort"], "high")
                os.environ["REVIEW_MODEL_VERIFY"] = "custom:test"
                self.assertEqual(cfg.stage_model("verify", cfg.model), "custom:test")

    def test_invalid_routing(self):
        for override in ({"provider": "x"}, {"model": "x"}, {"reasoning_effort": "typo"}):
            with self.assertRaises(ValidationError):
                RunPolicy(stages={"verify": override})

    async def test_gateway_uses_symphony_registry(self):
        from core_harness import CoreHarness
        from types import SimpleNamespace
        from garmrr.harness import session
        from garmrr.settings import Settings, provider_key_name

        async def respond(harness, message):
            self.assertIn("vercel", harness.registry.namespaces())
            self.assertEqual(harness.model_id, "vercel:openai/gpt-5.4-mini")
            self.assertEqual(harness.reasoning_effort, "medium")
            return SimpleNamespace(output_text="ok", usage=SimpleNamespace(model_dump=dict), tool_calls=[])

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gateway.yaml"
            path.write_text("defaults: {provider: vercel, model: openai/gpt-5.4-mini, reasoning_effort: medium}")
            self.assertEqual(provider_key_name("VERCEL", {}), "AI_GATEWAY_API_KEY")
            for name in ("AI_GATEWAY_API_KEY", "VERCEL_AI_GATEWAY_API_KEY"):
                env = {"GARMRR_RUN_CONFIG": str(path), name: "fixture"}
                with patch.dict(os.environ, env, clear=True), patch.object(CoreHarness, "run", respond):
                    self.assertEqual(provider_key_name("vercel", env), name)
                    await session.complete(Settings.load().model, "test", {})
