"""What the agent can read and run for one review: a hosted sandbox, a local snapshot or only the diff."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from pathlib import Path

from garmrr.adapters.sandbox.docker import lazy_shell
from garmrr.agent.tools.files import RepoTools, resolve
from garmrr.models.diff import changes, patch_lines
from garmrr.settings import policy

NO_CONTEXT = "Repository context unavailable; reviewed patches only."
SANDBOX_LOST = "Sandbox unavailable for part of this review, findings may be missing"


class PatchCodebase:
    """Only the diff. Evidence must be visible in it."""

    mode, tools, shell = "diff", (), None

    def __init__(self, patches, warning=None):
        self.lines, self.warning = patch_lines(patches), warning

    async def cite(self, path, revision, start, end):
        return {n: self.lines[path, revision, n] for n in range(start, end + 1) if (path, revision, n) in self.lines}


class Codebase:
    """Pinned head and base revisions. With a shell the agent needs no other way to read them."""

    def __init__(self, text, tools=(), shell=None, lost=lambda: False):
        self.text, self.shell, self.lost = text, shell, lost
        self.tools, self.mode = ((), "shell") if shell else (tools, "tools")

    @property
    def warning(self):
        return SANDBOX_LOST if self.lost() else None

    async def cite(self, path, revision, start, end):
        lines = await self.text(path, revision)
        return dict(list(enumerate(lines, 1))[start - 1:end])


def local(pr):
    snapshot = pr.get("snapshot") or {}
    head = resolve(snapshot.get("head"))
    if head is None or not Path(head).is_dir():
        return None
    base, history = (resolve(snapshot[k]) if snapshot.get(k) else None for k in ("base", "history"))
    budget = policy()
    return RepoTools(head, base, exclude=tuple(pr.get("exclude") or ()), history=history,
                     max_calls=budget.limits("review")["max_tool_calls"], max_bytes=budget.repository_bytes,
                     output_bytes=budget.tool_output_bytes)


@asynccontextmanager
async def open_codebase(pr, files, sandbox=None):
    async with AsyncExitStack() as stack:
        codebase = None
        try:
            if sandbox:
                await sandbox.open()
                codebase = Codebase(sandbox.text, shell=sandbox.bash, lost=lambda: sandbox.lost)
            elif repo := local(pr):
                shell = await stack.enter_async_context(lazy_shell(repo))
                codebase = Codebase(partial(asyncio.to_thread, repo.text), repo.tools(), shell)
        except Exception as error:
            print("codebase unavailable", type(error).__name__, flush=True)
        wanted = sandbox or pr.get("snapshot")
        yield codebase or PatchCodebase(changes(files)[0], NO_CONTEXT if wanted else None)
