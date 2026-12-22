"""The host provides pinned byte streams. Only the isolated guest extracts files."""

import asyncio
import base64
import json
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from importlib.resources import files

from garmrr.client.sandbox.remote import sprite_instance

source = ContextVar("snapshot_streams", default=None)


class Workspace:
    def __init__(self, box, deadline, budget):
        self.box, self.deadline, self.budget = box, deadline, budget
        self.lock = asyncio.Lock()
        self.lost = False  # A tool call failed because the sandbox did, not the command.

    async def command(self, *args, timeout=30):
        from sprites import ExecError

        async with self.lock:
            try:
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Sprite expired")
                async with asyncio.timeout(remaining):
                    result = await self.box.run(*args, timeout=timeout, capture_output=True, check=True)
            except Exception as exc:
                if time.monotonic() >= self.deadline or not isinstance(exc, (ExecError, TimeoutError)):
                    self.lost = True
                raise
            return (result.stdout or b"").decode("utf-8", "replace")

    async def call(self, op, **params):
        encoded = base64.b64encode(json.dumps(dict(op=op, **params)).encode()).decode()
        return await self.command("python3", "-I", "/tmp/runner.py", encoded)

    async def bash(self, command):
        return await self.command("bash", "-c",
            'cd /tmp/review/head && { timeout "$1" bash -c "$2" 2>&1 | head -c 8000; echo exit=${PIPESTATUS[0]}; }',
            "review", str(self.budget.command_seconds), command, timeout=self.budget.command_seconds + 4)


@asynccontextmanager
async def open_workspace(streams, tools_source, exclude, budget):
    lifetime = budget.model_copy(update={"lifetime_seconds": budget.workspace_seconds})
    async with sprite_instance(lifetime) as (box, deadline):
        workspace = Workspace(box, deadline, budget)
        fs = box.filesystem("/")
        for name in ("runner.py", "extract.py"):
            await (fs / ("/tmp/" + name)).write_bytes(files("garmrr.client.sandbox").joinpath(name).read_bytes())
        await (fs / "/tmp/repository.py").write_bytes(tools_source)
        for revision in ("base", "head"):
            count = 0
            chunks = iter(streams.archive(revision))
            while (chunk := await asyncio.to_thread(next, chunks, None)) is not None:
                count += 1
                await (fs / f"/tmp/{revision}.part-{count:06d}").write_bytes(chunk)
            if not count:
                raise ValueError("Empty repository archive")
            await workspace.command("sh", "-ec",
                f"cat /tmp/{revision}.part-* > /tmp/{revision}.tar.gz && rm /tmp/{revision}.part-*")
        await (fs / "/tmp/history.json").write_bytes(json.dumps(await asyncio.to_thread(streams.history)).encode())
        await workspace.call("prepare", exclude=exclude)
        yield workspace
