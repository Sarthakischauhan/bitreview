"""Disposable Docker Desktop workspace. No checkout mount or host shell."""

import asyncio
import uuid
import logging
import sys
from contextlib import asynccontextmanager


async def docker(*args, data=None):
    process = await asyncio.create_subprocess_exec(
        "docker", *args, stdin=asyncio.subprocess.PIPE if data else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await process.communicate(data)
    except BaseException:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if process.returncode:
        raise RuntimeError(err.decode(errors="replace")[:500] or "Docker command failed")
    return out.decode(errors="replace")


@asynccontextmanager
async def workspace(data, budget):
    name = "garmrr-" + uuid.uuid4().hex
    try:
        await docker(
            "run", "--detach", "--rm", "--name", name, "--network=none",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--user=65534:65534", "--pids-limit=128", "--memory=1g", "--cpus=1",
            "--tmpfs=/tmp:rw,exec,nosuid,nodev,size=512m,mode=1777",
            "--log-driver=none", "python:3.12-slim", "sleep", str(budget.lifetime_seconds),
        )
        await docker(
            "exec", "-i", name, "sh", "-ec",
            "mkdir -p /tmp/review/base /tmp/review/head && "
            "tar --no-same-owner -xzf - -C /tmp/review", data=data,
        )

        async def execute(command):
            return await docker(
                "exec", "-w", "/tmp/review/head", name, "bash", "-c",
                'timeout -k 1 "$1" bash -c "$2" 2>&1 | head -c 8000; echo exit=${PIPESTATUS[0]}',
                "review", str(budget.command_seconds), command,
            )

        yield execute
    finally:
        original = sys.exception()
        try:
            await asyncio.shield(docker("rm", "-f", name))
        except (RuntimeError, OSError) as exc:
            if "No such container" not in str(exc):
                if original is None:
                    raise
                logging.getLogger(__name__).warning("Docker cleanup failed for %s", name, exc_info=True)
