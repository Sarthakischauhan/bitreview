"""Optional isolated execution for the verification pass. Never execute locally."""

import asyncio
import io
import shlex
import tarfile
from contextlib import AsyncExitStack, asynccontextmanager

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


SETUP = "mkdir -p /tmp/review/head /tmp/review/base && tar -xzf /tmp/revisions.tar.gz -C /tmp/review"


@asynccontextmanager
async def e2b_shell(data, budget):
    from e2b import AsyncSandbox

    box = await AsyncSandbox.create(
        timeout=budget.lifetime_seconds, secure=True,
        allow_internet_access=False, network={"allow_public_traffic": False},
    )
    try:
        await box.files.write("/tmp/revisions.tar.gz", data)
        await box.commands.run(SETUP, timeout=15)

        async def run(cmd):
            result = await box.commands.run(cmd, cwd="/tmp/review/head", timeout=budget.command_seconds + 4)
            return result.stdout[:8000]

        yield run
    finally:
        await asyncio.shield(box.kill())


@asynccontextmanager
async def sprite_shell(data, budget):
    import os
    import time
    import uuid
    from sprites import AsyncSpritesClient, NetworkPolicy, PolicyRule

    deadline = int(time.time() + budget.lifetime_seconds + 0.999)
    name = f"garmrr-{deadline}-{uuid.uuid4().hex[:20]}"
    async with AsyncSpritesClient(token=os.environ["SPRITES_TOKEN"]) as client:
        print("creating sprite", name, flush=True)
        started = time.monotonic()
        timer = None

        async def expire():
            await asyncio.sleep(max(0, started + budget.lifetime_seconds - time.monotonic()))
            await client.destroy_sprite(name)

        try:
            async with asyncio.timeout(budget.lifetime_seconds):
                box = await client.create_sprite(name)
            timer = asyncio.create_task(expire())
            # Empty rules allow internet. Require a non-resolving allowlist before sending any source.
            rules = NetworkPolicy(rules=[PolicyRule(domain="garmrr.invalid", action="allow")])
            await box.update_network_policy(rules)
            current = await box.get_network_policy()
            if current.rules != rules.rules:
                raise RuntimeError("Sprite network policy was not confirmed")
            fs = box.filesystem("/")
            # Sprites 2 file API writes are limited to 16 MiB per request.
            for i in range(0, len(data), 8_388_608):
                part = fs / f"/tmp/garmrr-part-{i:010d}"
                await part.write_bytes(data[i:i + 8_388_608])
            setup = "cat /tmp/garmrr-part-* >/tmp/revisions.tar.gz && " + SETUP
            await box.run("bash", "-c", setup, capture_output=True, timeout=30, check=True)

            async def run(cmd):
                if time.monotonic() - started >= budget.lifetime_seconds:
                    raise TimeoutError("Sprite lifetime exceeded")
                result = await box.run(
                    "bash", "-c", cmd, capture_output=True, cwd="/tmp/review/head",
                    timeout=budget.command_seconds + 4, check=True,
                )
                return (result.stdout or b"")[:8000].decode("utf-8", "replace")

            yield run
        finally:
            if timer is not None and not timer.done():
                timer.cancel()
            if timer is not None:
                await asyncio.gather(timer, return_exceptions=True)
            if timer is None or timer.cancelled() or timer.exception() is not None:
                await asyncio.shield(client.destroy_sprite(name))
            print("deleted sprite", name, "elapsed_seconds", round(time.monotonic() - started, 2), flush=True)


@asynccontextmanager
async def verification_tools(repository):
    tools = repository.tools()
    backend = Settings.load().backend
    if backend == "snapshot":
        yield tools
        return
    from garmrr.execution.addon import VerificationTools
    from garmrr.execution.docker import workspace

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
