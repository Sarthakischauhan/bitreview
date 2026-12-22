"""One Sprite per pull request. It clones the code itself and is rolled back after running PR code.

PR code can use sudo in there, so nothing it touched is trusted. A checkpoint taken right after the
clone is restored before the next read. Checkpoints live outside the guest, so code inside cannot edit them.
"""

import asyncio
import base64
import json
import re
import time
import uuid
from contextlib import AsyncExitStack, nullcontext
from contextvars import ContextVar
from importlib.resources import files

from garmrr.adapters.sandbox.remote import restrict, sprite_instance
from garmrr.adapters.sandbox.shell import bounded
from garmrr.settings import policy

HOME = "/home/sprite/garmrr"
CLONE_SECONDS = 300
RESTORE_SECONDS = 90
checkout = ContextVar("checkout", default=None)


class Workspace:
    def __init__(self, box, deadline, budget):
        self.box, self.deadline, self.budget = box, deadline, budget
        self.checkpoint = None
        self.dirty = False
        self.lost = False  # A call failed because the sandbox did, not the command.
        self.lock = asyncio.Lock()

    async def command(self, *args, timeout=30, cwd=None):
        from sprites import ExecError

        try:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Sprite expired")
            async with asyncio.timeout(remaining):
                result = await self.box.run(*args, timeout=timeout, capture_output=True, check=True, cwd=cwd)
        except Exception as exc:
            if time.monotonic() >= self.deadline or not isinstance(exc, (ExecError, TimeoutError)):
                self.lost = True
            raise
        return (result.stdout or b"").decode("utf-8", "replace")

    async def write(self, name, data):
        await (self.box.filesystem("/") / f"{HOME}/{name}").write_bytes(data)

    async def runner(self, op, timeout=30, **params):
        encoded = base64.b64encode(json.dumps(dict(op=op, **params)).encode()).decode()
        return await self.command("python3", "-I", HOME + "/runner.py", encoded, timeout=timeout)

    async def call(self, op, **params):
        """Run a file tool against source that no PR code has touched."""
        async with self.lock:
            if self.dirty:
                await self.restore()
            return await self.runner(op, **params)

    async def bash(self, command):
        async with self.lock:
            self.dirty = True
            seconds = self.budget.command_seconds
            return await self.command(*bounded(command, seconds), timeout=seconds + 4, cwd=HOME + "/review/head")

    async def save(self):
        await self.command("sync")
        comment = "garmrr-" + uuid.uuid4().hex
        self.raise_errors(await self.box.create_checkpoint(comment))
        self.checkpoint = next((c.id for c in await self.box.list_checkpoints() if c.comment == comment), None)
        if not self.checkpoint:
            raise RuntimeError("Sprite checkpoint was not saved")

    async def restore(self):
        """Restores finish in the background, so wait until a file written just before is gone."""
        started = time.monotonic()
        try:
            await self.write("stale", b"")
            self.raise_errors(await self.box.restore_checkpoint(self.checkpoint, timeout=RESTORE_SECONDS))
            until = min(started + RESTORE_SECONDS, self.deadline)
            while not await self.is_clean():
                if time.monotonic() >= until:
                    raise TimeoutError("Sprite restore did not finish")
                await asyncio.sleep(0.5)
            await restrict(self.box)
        except Exception:
            self.lost = True
            raise
        self.dirty = False
        print("restored sprite elapsed_seconds", round(time.monotonic() - started, 2), flush=True)

    async def is_clean(self):
        try:
            await self.box.run("test", "!", "-e", HOME + "/stale", "-a", "-f", HOME + "/history.json",
                               timeout=10, capture_output=True, check=True)
            return True
        except Exception:  # Still old, or restarting.
            return False

    @staticmethod
    def raise_errors(messages):
        for message in messages:
            if message.type == "error":
                raise RuntimeError("Sprite checkpoint failed")


class Checkout:
    """The commits one review needs. The Sprite starts on first use and serves every batch."""

    def __init__(self, repository, base, head, exclude=(), paths=(), token=nullcontext):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repository) or ".." in repository:
            raise ValueError("Invalid repository")
        if not all(re.fullmatch("[0-9a-f]{40,64}", sha) for sha in (base, head)):
            raise ValueError("Invalid revision")
        self.source = dict(url=f"https://github.com/{repository}.git", base=base, head=head,
                           exclude=list(exclude), paths=list(paths))
        self.token = token
        self.stack = AsyncExitStack()
        self.lock = asyncio.Lock()
        self.workspace = None
        self.failed = False

    async def __aenter__(self):
        self.active = checkout.set(self)
        return self

    async def __aexit__(self, *exc):
        checkout.reset(self.active)
        await self.stack.aclose()

    async def open(self, tools_source):
        async with self.lock:
            if self.failed or (self.workspace and self.workspace.lost):
                raise RuntimeError("Sandbox is no longer available")
            if self.workspace is None:
                try:
                    self.workspace = await self.start(tools_source)
                except BaseException:
                    self.failed = True
                    raise
            return self.workspace

    async def start(self, tools_source):
        budget = policy().sandbox
        lifetime = budget.model_copy(update={"lifetime_seconds": budget.workspace_seconds})
        box, deadline = await self.stack.enter_async_context(sprite_instance(lifetime))
        workspace = Workspace(box, deadline, budget)
        await workspace.command("mkdir", "-p", HOME)
        await workspace.write("runner.py", files("garmrr.adapters.sandbox").joinpath("runner.py").read_bytes())
        await workspace.write("repository.py", tools_source)
        await restrict(box, "github.com")
        # The token is revoked when this block ends, before any PR code can run.
        with self.token() as token:
            if token:
                basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
                # Sent as a file. The SDK puts exec arguments and env in the request URL.
                await workspace.write("git-auth", (
                    f'[http "https://github.com/"]\n\textraheader = Authorization: Basic {basic}\n').encode())
            await workspace.runner("clone", args=self.source, timeout=CLONE_SECONDS)
        await restrict(box)
        await workspace.save()
        return workspace
