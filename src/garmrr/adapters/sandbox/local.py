"""Lazy disposable shell for reviews whose source is on this host. No shell ever runs on the host."""

import asyncio
import io
import tarfile
from contextlib import AsyncExitStack, asynccontextmanager

from garmrr.adapters.sandbox.docker import docker_shell
from garmrr.adapters.sandbox.e2b import e2b_shell
from garmrr.adapters.sandbox.sprites import sprite_shell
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
async def lazy_shell(repository):
    """Yield run(command), or None when no sandbox is configured. The sandbox starts on first use."""
    backend = Settings.load().backend
    if backend == "snapshot":
        yield None
        return
    factory = {"docker": docker_shell, "sprites": sprite_shell, "e2b": e2b_shell}[backend]
    budget = policy().sandbox
    remaining, run, lock = budget.commands, None, asyncio.Lock()
    async with AsyncExitStack() as stack:
        async def shell(command):
            nonlocal remaining, run
            async with lock:
                if remaining == 0:
                    raise RuntimeError("Sandbox command budget exhausted")
                if remaining is not None:
                    remaining -= 1
                if run is None:
                    data = await asyncio.to_thread(archive, repository)
                    run = await stack.enter_async_context(factory(data, budget))
                return await run(command)

        yield shell
