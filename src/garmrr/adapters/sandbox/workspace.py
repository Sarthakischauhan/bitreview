"""Hosted sandboxes for one review batch. Only isolated guests extract pinned archives.

Evidence and execution use separate Sprites. Guest users have passwordless sudo, so file
permissions cannot protect source or tools from PR code running in the same machine."""

import asyncio
import base64
import json
import time
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from importlib.resources import files

from garmrr.adapters.sandbox.remote import sprite_instance
from garmrr.adapters.sandbox.shell import bounded

source = ContextVar("snapshot_streams", default=None)


class Guest:
    """One Sprite holding both pinned revisions."""

    def __init__(self, box, deadline):
        self.box, self.deadline = box, deadline
        self.lock = asyncio.Lock()
        self.lost = False  # A call failed because the sandbox did, not the command.

    async def command(self, *args, timeout=30, cwd=None):
        from sprites import ExecError

        async with self.lock:
            try:
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Sprite expired")
                async with asyncio.timeout(remaining):
                    result = await self.box.run(
                        *args, timeout=timeout, capture_output=True, check=True, cwd=cwd)
            except Exception as exc:
                if time.monotonic() >= self.deadline or not isinstance(exc, (ExecError, TimeoutError)):
                    self.lost = True
                raise
            return (result.stdout or b"").decode("utf-8", "replace")

    async def call(self, op, **params):
        encoded = base64.b64encode(json.dumps(dict(op=op, **params)).encode()).decode()
        return await self.command("python3", "-I", "/tmp/runner.py", encoded)


class Workspace:
    """Read evidence from one guest and run commands in another, started on first use."""

    def __init__(self, reader, start, budget):
        self.reader, self.start, self.budget = reader, start, budget
        self.shell = None
        self.failed = False
        self.lock = asyncio.Lock()

    @property
    def lost(self):
        return self.failed or self.reader.lost or bool(self.shell and self.shell.lost)

    async def call(self, op, **params):
        return await self.reader.call(op, **params)

    async def bash(self, command):
        async with self.lock:
            if self.shell is None:
                try:
                    self.shell = await self.start()
                    self.failed = False  # A retry recovered, so nothing was missed.
                except Exception:
                    self.failed = True
                    raise
        seconds = self.budget.command_seconds
        return await self.shell.command(*bounded(command, seconds), timeout=seconds + 4, cwd="/tmp/review/head")


@asynccontextmanager
async def open_guest(streams, tools_source, exclude, budget, seconds):
    lifetime = budget.model_copy(update={"lifetime_seconds": seconds})
    async with sprite_instance(lifetime) as (box, deadline):
        guest = Guest(box, deadline)
        fs = box.filesystem("/")
        for name in ("runner.py", "extract.py"):
            await (fs / ("/tmp/" + name)).write_bytes(files("garmrr.adapters.sandbox").joinpath(name).read_bytes())
        await (fs / "/tmp/repository.py").write_bytes(tools_source)
        for revision in ("base", "head"):
            count = 0
            chunks = iter(streams.archive(revision))
            while (chunk := await asyncio.to_thread(next, chunks, None)) is not None:
                count += 1
                await (fs / f"/tmp/{revision}.part-{count:06d}").write_bytes(chunk)
            if not count:
                raise ValueError("Empty repository archive")
            await guest.command("sh", "-ec",
                f"cat /tmp/{revision}.part-* > /tmp/{revision}.tar.gz && rm /tmp/{revision}.part-*")
        await guest.call("prepare", exclude=exclude)
        yield guest


@asynccontextmanager
async def open_workspace(streams, tools_source, exclude, budget):
    async with AsyncExitStack() as stack:
        def start(seconds):
            return stack.enter_async_context(open_guest(streams, tools_source, exclude, budget, seconds))

        reader = await start(budget.workspace_seconds)
        history = json.dumps(await asyncio.to_thread(streams.history)).encode()
        await (reader.box.filesystem("/") / "/tmp/history.json").write_bytes(history)
        # The shell never outlives the reader it is checked against.
        yield Workspace(reader, lambda: start(max(1, int(reader.deadline - time.monotonic()))), budget)
