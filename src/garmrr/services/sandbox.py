"""One Fly Sprite per pull request: clone the commits, serve files, run tests, undo what they did.

PR code can use sudo in there, so nothing it touched is trusted. A checkpoint taken right after the
clone is restored before the next read. Checkpoints live outside the guest, so code inside cannot edit them.
"""

import asyncio
import base64
import json
import logging
import re
import time
from contextlib import AsyncExitStack, nullcontext, suppress
from fnmatch import fnmatchcase
from importlib.resources import files

from garmrr.adapters.sandbox.shell import bounded
from garmrr.adapters.sandbox.sprites import create_sprite, reap
from garmrr.settings import policy

HOME = "/home/sprite/garmrr"
CLONE_SECONDS = 300
RESTORE_SECONDS = 90
ARGUMENT = 7000  # Fly rejects a command argument over 8 KB. Longer input goes in a file.
log = logging.getLogger(__name__)


class Sandbox:
    """The Sprite starts on first use, serves every batch and is deleted on exit."""

    def __init__(self, repository, base, head, exclude=(), paths=(), token=nullcontext, read=None):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repository) or ".." in repository:
            raise ValueError("Invalid repository")
        if not all(re.fullmatch("[0-9a-f]{40,64}", sha) for sha in (base, head)):
            raise ValueError("Invalid revision")
        self.source = dict(url=f"https://github.com/{repository}.git", base=base, head=head,
                           exclude=list(exclude), paths=list(paths))
        self.token, self.read = token, read
        self.texts = {}
        self.stack = AsyncExitStack()
        self.lock = asyncio.Lock()
        self.sprite = self.checkpoint = None
        self.dirty = False  # PR code ran since the last restore.
        self.failed = False

    async def text(self, path, revision):
        """The lines of a file as GitHub has them. Nothing that ran in the Sprite can change these."""
        key = path, revision
        if key not in self.texts:
            hidden = any(fnmatchcase(path, p) for p in self.source["exclude"])
            found = None if hidden else await asyncio.to_thread(self.read, self.source[revision], path)
            self.texts[key] = (found or "").splitlines()
        return self.texts[key]

    @property
    def lost(self):
        return self.failed or bool(self.sprite and self.sprite.lost)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.stack.aclose()

    async def open(self):
        async with self.lock:
            if self.sprite and self.sprite.lost and not self.failed:
                with suppress(Exception):  # Clears the mark if it works.
                    await self.sprite.run("true", timeout=10)
            if self.lost:
                raise RuntimeError("Sandbox is no longer available")
            if self.checkpoint is None:
                try:
                    await self.start()
                except BaseException:
                    self.failed = True
                    raise
        return self

    async def start(self):
        sprite = self.sprite = await self.stack.enter_async_context(create_sprite(policy().sandbox.workspace_seconds))
        await sprite.run("mkdir", "-p", HOME)
        await sprite.write(HOME + "/guest.py", files("garmrr.adapters.sandbox").joinpath("guest.py").read_bytes())
        await sprite.write(HOME + "/repository.py", files("garmrr.agent.tools").joinpath("files.py").read_bytes())
        await sprite.allow_network("github.com")
        # The token is revoked when this block ends, before any PR code can run.
        with self.token() as token:
            if token:
                basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
                # Sent as a file. The SDK puts exec arguments and env in the request URL.
                await sprite.write(HOME + "/git-auth", (
                    f'[http "https://github.com/"]\n\textraheader = Authorization: Basic {basic}\n').encode())
            await self.guest("clone", args=self.source, timeout=CLONE_SECONDS)
        await sprite.allow_network()
        self.checkpoint = await sprite.checkpoint()

    async def guest(self, op, timeout=30, **params):
        encoded = base64.b64encode(json.dumps(dict(op=op, **params)).encode()).decode()
        if len(encoded) > ARGUMENT:
            await self.sprite.write(HOME + "/request", encoded.encode())
            encoded = "@request"
        return await self.sprite.run("python3", "-I", HOME + "/guest.py", encoded, timeout=timeout)

    async def call(self, op, **params):
        """Run a file tool against source that no PR code has touched."""
        async with self.lock:
            if self.dirty:
                await self.undo()
            return await self.guest(op, **params)

    async def bash(self, command):
        async with self.lock:
            self.dirty = True
            seconds = policy().sandbox.command_seconds
            if len(command.encode()) > ARGUMENT:
                await self.sprite.write(HOME + "/command", command.encode())
                command = f". {HOME}/command"
            return await self.sprite.run(*bounded(command, seconds), timeout=seconds + 4, cwd=HOME + "/review/head")

    async def undo(self):
        """Restores finish in the background, so wait until a file written just before is gone."""
        started = time.monotonic()
        try:
            await self.sprite.write(HOME + "/stale", b"")
            await self.sprite.restore(self.checkpoint, RESTORE_SECONDS)
            until = min(started + RESTORE_SECONDS, self.sprite.deadline)
            while not await self.sprite.succeeds("test", "!", "-e", HOME + "/stale", "-a", "-f", HOME + "/history.json"):
                if time.monotonic() >= until:
                    raise TimeoutError("Sprite restore did not finish")
                await asyncio.sleep(0.5)
            await self.sprite.allow_network()
        except Exception:
            self.failed = True
            raise
        self.dirty = False
        print("restored sprite elapsed_seconds", round(time.monotonic() - started, 2), flush=True)


async def cleanup():
    """Delete Sprites that outlived a crashed process. Runs for as long as garmrr does."""
    while True:
        try:
            await reap()
        except Exception as exc:
            log.warning("Sprite cleanup unavailable: %s", type(exc).__name__)
        await asyncio.sleep(60)
