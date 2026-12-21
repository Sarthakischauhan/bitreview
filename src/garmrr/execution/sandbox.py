"""Optional isolated execution for the verification pass. No host shell."""

import asyncio
import io
import shlex
import tarfile
from contextlib import asynccontextmanager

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
    if backend == "snapshot":
        yield tools
        return
    from garmrr.execution.addon import VerificationTools

    sandbox = None
    execute = None
    lock = asyncio.Lock()
    budget = policy().sandbox
    remaining = budget.commands

    async def bash(command: str):
        """Test a hypothesis in a temporary Linux sandbox. Run from head, compare ../base. No network. Confirm code with read_file."""
        nonlocal sandbox, remaining
        async with lock:
            if remaining == 0 or not command or len(command) > 4000:
                return "Command budget exceeded"
            if remaining is not None:
                remaining -= 1
            if execute is not None:
                return await execute(command)
            if backend != "e2b":
                raise RuntimeError("Sandbox unavailable")
            if sandbox is None:
                from e2b import AsyncSandbox

                data = await asyncio.to_thread(archive, repository)
                sandbox = await AsyncSandbox.create(
                    timeout=budget.lifetime_seconds,
                    secure=True,
                    allow_internet_access=False,
                    network={"allow_public_traffic": False},
                )
                await sandbox.files.write("/tmp/revisions.tar.gz", data)
                await sandbox.commands.run(
                    "mkdir -p /tmp/review/head /tmp/review/base && tar -xzf /tmp/revisions.tar.gz -C /tmp/review",
                    timeout=15,
                )
            cmd = f"timeout {budget.command_seconds}s bash -c " + shlex.quote(command)
            result = await sandbox.commands.run(
                f"({cmd}; echo exit=$?) 2>&1 | head -c 8000", cwd="/tmp/review/head", timeout=budget.command_seconds + 4
            )
            return result.stdout[:8000]

    if backend == "docker":
        from garmrr.execution.docker import workspace

        data = await asyncio.to_thread(archive, repository)
        async with workspace(data, budget) as execute:
            yield VerificationTools(tools, bash)
        return
    try:
        yield VerificationTools(tools, bash)
    finally:
        if sandbox is not None:
            await asyncio.shield(sandbox.kill())
