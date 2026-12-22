"""Reclaim expired Garmrr Sprites even when a previous reviewer exited abruptly."""

import asyncio
import logging
import os
import re
import time

log = logging.getLogger(__name__)


async def sweep(client):
    from sprites import ListOptions

    options = ListOptions(prefix="garmrr-")
    expired = []
    while True:
        page = await client.list_sprites(options)
        for sprite in page.sprites:
            match = re.fullmatch(r"garmrr-([0-9]{10})-[0-9a-f]{20}", sprite.name)
            if match and int(match[1]) <= time.time():
                expired.append(sprite.name)
        if not page.has_more:
            break
        if not page.next_continuation_token or page.next_continuation_token == options.continuation_token:
            raise RuntimeError("Missing Sprite continuation token")
        options.continuation_token = page.next_continuation_token
    for name in expired:
        try:
            await client.destroy_sprite(name)
        except Exception:
            log.warning("Failed to reclaim expired Sprite %s", name)


async def reap():
    from sprites import AsyncSpritesClient

    async with AsyncSpritesClient(token=os.environ["SPRITES_TOKEN"]) as client:
        await sweep(client)


async def watch():
    while True:
        try:
            await reap()
        except Exception as exc:
            log.warning("Sprite cleanup unavailable: %s", type(exc).__name__)
        await asyncio.sleep(60)


if __name__ == "__main__":
    asyncio.run(reap())
