import io
import os
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from core_harness import Checkpoint
from garmrr.harness.extensions import ReviewSkills, addons, catalog
from garmrr.harness.tools.verification import verification_tools
from garmrr.observability.tracing import span
from garmrr.harness.tools.repository import RepoTools, snapshot_from_files


class Extensions(unittest.IsolatedAsyncioTestCase):
    async def test_bundled_skills_and_journal(self):
        skills = catalog()
        self.assertEqual(set(skills), {"api", "concurrency", "regression"})
        from core_harness import CoreHarness, HarnessConfig

        skill = ReviewSkills({"plan": {"risks": [{"focus": "api"}, {"focus": "../../etc"}]}})
        harness = CoreHarness(registry=None, model_id="test", system_prompt="review",
                              config=HarnessConfig(), addons=addons(None, skill))
        self.assertEqual(harness.system_prompt, "review\n\n" + skills["api"])
        self.assertEqual(addons(None), [])
        with TemporaryDirectory() as directory:
            store = addons(Path(directory))[0].store
            await store.save_checkpoint(checkpoint=Checkpoint(session_id="run", turn=1, status="completed"))
            reopened = addons(Path(directory))[0].store
            checkpoint = await reopened.load_checkpoint(session_id="run")
            self.assertEqual(checkpoint.status, "completed")
            self.assertIsNone(await reopened.load_checkpoint(session_id="other"))

    @patch("garmrr.observability.tracing.tracer")
    def test_no_exception_content(self, tracer):
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        from opentelemetry.sdk.trace.sampling import ALWAYS_ON
        provider = TracerProvider(sampler=ALWAYS_ON)
        exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer.return_value = provider.get_tracer("test")
        with self.assertRaises(ValueError), span("garmrr.verify"):
            raise ValueError("private text")
        (record,) = exporter.get_finished_spans()
        self.assertNotIn("private text", record.to_json())
        self.assertTrue(record.attributes["error"])
        provider.shutdown()

    @patch.dict(os.environ, EXECUTION_BACKEND="e2b")
    @patch("e2b.AsyncSandbox.create", new_callable=AsyncMock)
    async def test_isolated_archive_and_cleanup(self, create):
        box = create.return_value
        box.commands.run.side_effect = [None, TimeoutError()]
        with TemporaryDirectory() as directory:
            head = snapshot_from_files(directory, "head", {"a": "ok", "secret": "excluded"})
            base = snapshot_from_files(directory, "base", {"a": "old"})
            with self.assertRaises(TimeoutError):
                async with verification_tools(RepoTools(head, base, exclude=["secret"])) as tools:
                    create.assert_not_called()
                    await tools[-1].execute(sink=None, args={"command": "cat a"})
            self.assertFalse(create.call_args.kwargs["allow_internet_access"])
            box.kill.assert_awaited_once()
            data = box.files.write.call_args.args[1]
            with tarfile.open(fileobj=io.BytesIO(data)) as bundle:
                self.assertEqual(bundle.getnames(), ["base/a", "head/a"])
