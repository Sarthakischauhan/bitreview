"""Try the hosted sandbox against real Fly before trusting it with a review."""

import time

import httpx

from garmrr.services.sandbox import HOME, Sandbox


async def check(repository, tools_source):
    """Clone the last two commits of a public repository, attack the copy and confirm it recovers."""
    api = f"https://api.github.com/repos/{repository}/commits"
    head, base = (c["sha"] for c in httpx.get(api, params={"per_page": 2}, timeout=30).raise_for_status().json())
    started = time.monotonic()

    def step(name, passed=True):
        nonlocal started
        print(f"{'ok  ' if passed else 'FAIL'} {name} ({time.monotonic() - started:.1f}s)", flush=True)
        started = time.monotonic()
        if not passed:
            raise SystemExit("Do not enable hosted reviews until this passes.")

    async with Sandbox(repository, base, head, paths=["README.md"]) as sandbox:
        await sandbox.open(tools_source)
        step("create Sprite, clone two commits, save checkpoint")

        async def read():
            return await sandbox.call("read_file", args={"path": "README.md"}, output_bytes=2000)

        before = await read()
        step("read a file", "README.md@head:1:" in before)
        out = await sandbox.bash("timeout 8 git ls-remote https://github.com/" + repository)
        step("network is blocked after the clone", "exit=0" not in out)
        out = await sandbox.bash("python3 -c 'import socket; socket.create_connection((\"api.sprites.dev\", 443), 8)'")
        reachable = "exit=0" in out
        step("Fly connector gateway is " + ("REACHABLE, so never grant a connector to garmrr Sprites" if reachable
                                            else "blocked too"))
        out = await sandbox.bash("true " + "x" * 20000 + "\necho long script ran")
        step("run a script longer than Fly's argument limit", "long script ran" in out)
        await sandbox.bash("echo forged > README.md; sudo sh -c 'echo forged > " + HOME + "/repository.py'")
        step("overwrite the source and tools as root")
        step("restore the checkpoint and read the original file", await read() == before)
    step("delete Sprite")
