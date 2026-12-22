"""Remote sandbox clients for E2B and Fly Sprites."""

import asyncio
import shlex
from contextlib import asynccontextmanager

from garmrr.adapters.sandbox.shell import bounded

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

        async def run(command):
            result = await box.commands.run(
                shlex.join(bounded(command, budget.command_seconds)),
                cwd="/tmp/review/head", timeout=budget.command_seconds + 4,
            )
            return result.stdout

        yield run
    finally:
        await asyncio.shield(box.kill())


async def restrict(box, *hosts):
    """Allow only these hosts. Empty rules would allow everything, so block with a name that never resolves."""
    from sprites import NetworkPolicy, PolicyRule

    rules = NetworkPolicy(rules=[PolicyRule(domain=h, action="allow") for h in hosts or ("garmrr.invalid",)])
    await box.update_network_policy(rules)
    if (await box.get_network_policy()).rules != rules.rules:
        raise RuntimeError("Sprite network policy was not confirmed")


@asynccontextmanager
async def sprite_instance(budget):
    import os
    import time
    import uuid
    from sprites import AsyncSpritesClient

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
            await restrict(box)
            yield box, started + budget.lifetime_seconds
        finally:
            if timer is not None and not timer.done():
                timer.cancel()
            if timer is not None:
                await asyncio.gather(timer, return_exceptions=True)
            if timer is None or timer.cancelled() or timer.exception() is not None:
                await asyncio.shield(client.destroy_sprite(name))
            print("deleted sprite", name, "elapsed_seconds", round(time.monotonic() - started, 2), flush=True)


@asynccontextmanager
async def sprite_shell(data, budget):
    import time

    async with sprite_instance(budget) as (box, deadline):
        fs = box.filesystem("/")
        # Sprites 2 file API writes are limited to 16 MiB per request.
        for i in range(0, len(data), 8_388_608):
            part = fs / f"/tmp/garmrr-part-{i:010d}"
            await part.write_bytes(data[i:i + 8_388_608])
        setup = "cat /tmp/garmrr-part-* >/tmp/revisions.tar.gz && " + SETUP
        await box.run("bash", "-c", setup, capture_output=True, timeout=30, check=True)

        async def run(command):
            if time.monotonic() >= deadline:
                raise TimeoutError("Sprite lifetime exceeded")
            result = await box.run(
                *bounded(command, budget.command_seconds), capture_output=True, cwd="/tmp/review/head",
                timeout=budget.command_seconds + 4, check=True,
            )
            return (result.stdout or b"").decode("utf-8", "replace")
        yield run
