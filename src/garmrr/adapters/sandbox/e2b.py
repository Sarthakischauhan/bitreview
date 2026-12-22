"""E2B sandboxes for proofs in local reviews."""

import asyncio
import shlex
from contextlib import asynccontextmanager

from garmrr.adapters.sandbox.shell import UNPACK, bounded


@asynccontextmanager
async def e2b_shell(data, budget):
    from e2b import AsyncSandbox

    box = await AsyncSandbox.create(
        timeout=budget.lifetime_seconds, secure=True,
        allow_internet_access=False, network={"allow_public_traffic": False},
    )
    try:
        await box.files.write("/tmp/revisions.tar.gz", data)
        await box.commands.run(UNPACK, timeout=15)

        async def run(command):
            result = await box.commands.run(
                shlex.join(bounded(command, budget.command_seconds)),
                cwd="/tmp/review/head", timeout=budget.command_seconds + 4,
            )
            return result.stdout

        yield run
    finally:
        await asyncio.shield(box.kill())
