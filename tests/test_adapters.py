import io
import os
import tarfile
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from core_harness import Checkpoint
from garmrr.adapters.symphony_journal import CheckpointJournal
from garmrr.adapters.sandbox.local import lazy_shell
from garmrr.adapters.tracing import span
from garmrr.agent.tools.files import RepoTools, snapshot_from_files


class Adapters(unittest.IsolatedAsyncioTestCase):
    async def test_journal_survives_reopening(self):
        with TemporaryDirectory() as directory:
            await CheckpointJournal(directory).save_checkpoint(
                checkpoint=Checkpoint(session_id="run", turn=1, status="completed"))
            reopened = CheckpointJournal(directory)
            self.assertEqual((await reopened.load_checkpoint(session_id="run")).status, "completed")
            self.assertIsNone(await reopened.load_checkpoint(session_id="other"))
            with self.assertRaises(ValueError):
                reopened.path("../escape")

    @patch("garmrr.adapters.tracing.tracer")
    def test_no_exception_content(self, tracer):
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        from opentelemetry.sdk.trace.sampling import ALWAYS_ON
        provider = TracerProvider(sampler=ALWAYS_ON)
        exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer.return_value = provider.get_tracer("test")
        with self.assertRaises(ValueError), span("garmrr.review"):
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
                async with lazy_shell(RepoTools(head, base, exclude=["secret"])) as shell:
                    create.assert_not_called()
                    await shell("cat a")
            self.assertFalse(create.call_args.kwargs["allow_internet_access"])
            box.kill.assert_awaited_once()
            data = box.files.write.call_args.args[1]
            with tarfile.open(fileobj=io.BytesIO(data)) as bundle:
                self.assertEqual(bundle.getnames(), ["base/a", "head/a"])
