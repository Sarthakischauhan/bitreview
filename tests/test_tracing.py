import asyncio
import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from core_ai import ModelRegistry
from core_ai.types import StreamEvent
from core_harness import HarnessLimitExceeded, Tool
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

from garmrr.adapters import symphony
from garmrr.adapters.tracing import span

SECRET = "ghp_" + "a1" * 15
FIELD = "langfuse.observation."


class Provider:
    """Calls report once, then answers, or hangs instead of answering."""

    def __init__(self, hang, reports):
        self.turns, self.hang, self.reports = 0, hang, reports

    async def stream(self, model, messages, tools=None, **options):
        self.turns += 1
        if self.turns <= self.reports:
            yield StreamEvent(type="toolcall_start", tool_call_id="c1", tool_name="report")
            yield StreamEvent(type="toolcall_delta", tool_call_id="c1", delta=json.dumps({"code": SECRET}))
        else:
            if self.hang:
                await asyncio.sleep(30)
            yield StreamEvent(type="text_delta", delta="All done.")
        yield StreamEvent(type="usage", prompt_tokens=100, completion_tokens=7, cache_read_tokens=40, total_tokens=107)
        yield StreamEvent(type="done")

    async def aclose(self):
        pass


class Tracing(unittest.IsolatedAsyncioTestCase):
    async def trace(self, capture, hang=False, reports=1, **limits):
        exporter = InMemorySpanExporter()
        provider = TracerProvider(sampler=ALWAYS_ON)
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        registry = ModelRegistry()
        registry.register("fake", Provider(hang, reports))

        async def report(code):
            return "refused: " + code

        self.log = io.StringIO()
        with patch.dict(os.environ, LANGFUSE_CAPTURE_CONTENT=capture), \
                patch("garmrr.adapters.tracing.tracer", return_value=provider.get_tracer("test")), \
                patch("core_ai.build_default_registry", return_value=registry), \
                contextlib.redirect_stderr(self.log), \
                contextlib.suppress(HarnessLimitExceeded), \
                span("garmrr.pull_request", "chain", session="me/shop#7"):
            data = {"patch": "private code"}
            await symphony.complete("fake:m", "Be careful.", data, [Tool(report)], limits)
        provider.shutdown()
        return exporter.get_finished_spans()

    async def test_each_turn_and_tool_call_has_input_and_output(self):
        spans = await self.trace("true")
        self.assertEqual([s.name for s in spans],
                         ["garmrr.turn", "report", "garmrr.turn", "garmrr.session", "garmrr.pull_request"])
        first, tool, last, session, _ = (s.attributes for s in spans)
        self.assertIn("private code", first[FIELD + "input"])
        self.assertIn("Be careful.", first[FIELD + "input"])
        self.assertIn("report", first[FIELD + "output"])
        self.assertEqual(json.loads(first[FIELD + "usage_details"]),
                         {"input": 60, "input_cached_tokens": 40, "output": 7})
        self.assertEqual((tool[FIELD + "type"], tool[FIELD + "level"]), ("tool", "WARNING"))
        self.assertIn("refused", tool[FIELD + "output"])
        # Later turns record what is new, not the whole conversation again.
        self.assertIn("refused", last[FIELD + "input"])
        self.assertNotIn("private code", last[FIELD + "input"])
        self.assertIn("All done.", last[FIELD + "output"])
        self.assertIn("All done.", session[FIELD + "output"])
        self.assertEqual({s.attributes["langfuse.session.id"] for s in spans}, {"me/shop#7"})
        self.assertEqual({s.parent.span_id for s in spans[:3]}, {spans[3].context.span_id})
        self.assertNotIn(SECRET, "".join(s.to_json() for s in spans))

    async def test_content_stays_out_unless_enabled(self):
        spans = await self.trace("")
        text = "".join(s.to_json() for s in spans) + self.log.getvalue()
        for private in ("private code", "Be careful.", "All done.", "me/shop#7", SECRET):
            self.assertNotIn(private, text)
        self.assertIn("tool report refused", self.log.getvalue())
        self.assertIn(FIELD + "usage_details", spans[0].attributes)

    async def test_repeated_refusals_end_the_session(self):
        spans = await self.trace("true", reports=50)
        self.assertEqual([s.name for s in spans].count("report"), 5)
        self.assertIn("stopped: refused_reports", self.log.getvalue())

    async def test_a_session_that_runs_out_of_time_shows_where(self):
        spans = await self.trace("true", hang=True, max_runtime_seconds=0.3)
        self.assertEqual([s.name for s in spans],
                         ["garmrr.turn", "report", "garmrr.turn", "garmrr.session", "garmrr.pull_request"])
        self.assertEqual(spans[2].attributes[FIELD + "status_message"], "max_runtime_seconds")
        self.assertIn("stopped: max_runtime_seconds", self.log.getvalue())
