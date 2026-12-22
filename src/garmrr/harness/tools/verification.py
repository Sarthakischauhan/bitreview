"""Attach a lazy sandbox shell to the verification stage."""

import asyncio
import io
import shlex
import tarfile
from contextlib import AsyncExitStack, asynccontextmanager

from garmrr.client.sandbox.docker import workspace
from garmrr.client.sandbox.remote import e2b_shell, sprite_shell
from garmrr.harness.tools.addon import VerificationTools
from garmrr.settings import Settings, policy


def archive(repository):
    stream = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=stream, mode="w:gz") as bundle:
        for revision in ("base", "head"):
            for name in repository.files(revision):
                _, path = repository.locate(revision, name)
                total += path.stat().st_size
                if total > 100_000_000:
                    raise ValueError("sandbox upload budget exceeded")
                bundle.add(path, arcname=revision + "/" + name, recursive=False)
    return stream.getvalue()


@asynccontextmanager
async def verification_tools(repository):
    tools = repository.tools()
    backend = Settings.load().backend
    if hasattr(repository, "workspace"):
        remaining = policy().sandbox.commands

        async def bash(command: str):
            """Test in the isolated head tree and compare ../base."""
            nonlocal remaining
            if remaining == 0:
                return "Command budget exceeded"
            if remaining is not None:
                remaining -= 1
            return await repository.workspace.bash(command)

        yield VerificationTools(tools, bash)
        return
    if backend == "snapshot":
        yield tools
        return

    factory = {"docker": workspace, "sprites": sprite_shell, "e2b": e2b_shell}[backend]
    lock = asyncio.Lock()
    budget = policy().sandbox
    remaining = budget.commands
    run = None
    async with AsyncExitStack() as stack:
        async def bash(command: str):
            """Test in the isolated head tree. Compare ../base. Confirm findings with read_file."""
            nonlocal remaining, run
            async with lock:
                if remaining == 0 or not command or len(command) > 4000:
                    return "Command budget exceeded"
                if remaining is not None:
                    remaining -= 1
                if run is None:
                    data = await asyncio.to_thread(archive, repository)
                    run = await stack.enter_async_context(factory(data, budget))
                if backend == "docker":
                    return await run(command)
                cmd = f"timeout {budget.command_seconds}s bash -c " + shlex.quote(command)
                return await run(f"({cmd}; echo exit=$?) 2>&1 | head -c 8000")

        yield VerificationTools(tools, bash)
