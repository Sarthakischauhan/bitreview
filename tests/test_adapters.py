import io
import os
import tarfile
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from core_harness import Checkpoint
from garmrr.adapters.symphony_journal import CheckpointJournal
from garmrr.adapters.sandbox.docker import lazy_shell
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

    @patch.dict(os.environ, EXECUTION_BACKEND="docker")
    @patch("garmrr.adapters.sandbox.docker.docker", new_callable=AsyncMock)
    async def test_container_starts_on_first_command_without_excluded_files(self, docker):
        with TemporaryDirectory() as directory:
            head = snapshot_from_files(directory, "head", {"a": "ok", "secret": "excluded"})
            base = snapshot_from_files(directory, "base", {"a": "old"})
            async with lazy_shell(RepoTools(head, base, exclude=["secret"])) as shell:
                docker.assert_not_called()
                await shell("cat a")
        start, upload, _, cleanup = docker.await_args_list
        self.assertIn("--network=none", start.args)
        self.assertEqual(cleanup.args[:2], ("rm", "-f"))
        with tarfile.open(fileobj=io.BytesIO(upload.kwargs["data"])) as bundle:
            self.assertEqual(bundle.getnames(), ["base/a", "head/a"])
