"""What the agent can read and run for one review: a hosted sandbox, a local snapshot or only the diff."""

import asyncio
import json
import re
from contextlib import AsyncExitStack, asynccontextmanager
from importlib.resources import files as resources
from pathlib import Path

from garmrr.adapters.sandbox.local import lazy_shell
from garmrr.adapters.sandbox.workspace import open_workspace, source
from garmrr.agent.tools.files import RepoTools, resolve
from garmrr.domain.findings import patch_lines
from garmrr.settings import policy

NO_CONTEXT = "Repository context unavailable; reviewed patches only."
SANDBOX_LOST = "sandbox unavailable for part of this review, findings may be missing"


class PatchCodebase:
    """Only the diff. Evidence must be visible in it."""

    mode, tools, shell, reads = "diff", (), None, frozenset()

    def __init__(self, patches, warning=None):
        self.lines, self.warning = patch_lines(patches), warning

    async def cite(self, path, revision, start, end):
        return {n: self.lines[path, revision, n] for n in range(start, end + 1) if (path, revision, n) in self.lines}


class Codebase:
    """Pinned head and base revisions behind the file tools."""

    mode = "tools"

    def __init__(self, tools, reads, read, shell, lost=lambda: False):
        self.tools, self.reads, self.read, self.shell, self.lost = tools, reads, read, shell, lost

    @property
    def warning(self):
        return SANDBOX_LOST if self.lost() else None

    async def cite(self, path, revision, start, end):
        text = await self.read(path=path, start_line=start, end_line=end, revision=revision)
        rows = (re.match(r".*?@(?:head|base):(\d+): (.*)", row) for row in text.splitlines())
        return {int(row[1]): row[2] for row in rows if row}


def local(pr, calls):
    snapshot = pr.get("snapshot") or {}
    head = resolve(snapshot.get("head"))
    if head is None or not Path(head).is_dir():
        return None
    base, history = (resolve(snapshot[k]) if snapshot.get(k) else None for k in ("base", "history"))
    budget = policy()
    options = dict(exclude=tuple(pr.get("exclude") or ()), history=history, output_bytes=budget.tool_output_bytes)
    repo = RepoTools(head, base, max_calls=calls, max_bytes=budget.repository_bytes, **options)
    checker = RepoTools(head, base, **options)  # Checking evidence never spends the agent's budget.
    return repo, lambda **args: asyncio.to_thread(checker.read_file, **args)


def hosted(workspace, calls):
    """Same tool schemas, but every call runs in the guest that holds the source."""
    budget = policy()
    left = {"calls": calls, "bytes": budget.repository_bytes}
    reads, lock = set(), asyncio.Lock()

    def wrap(name):
        async def invoke(**args):
            async with lock:
                if 0 in left.values():
                    return "Repository tool budget exhausted"
                if left["calls"] is not None:
                    left["calls"] -= 1
                limit = min((v for v in (left["bytes"], budget.tool_output_bytes) if v is not None), default=None)
                result = json.loads(await workspace.call(name, args=args, output_bytes=limit))
                text = result["text"]
                if left["bytes"] is not None:
                    text = text.encode()[:left["bytes"]].decode(errors="ignore")
                    left["bytes"] -= len(text.encode())
                reads.update(result["reads"])
                return text
        return invoke

    async def read(**args):
        return json.loads(await workspace.call("read_file", args=args, output_bytes=budget.tool_output_bytes))["text"]

    return Codebase(RepoTools(".").tools(wrap=wrap), reads, read, workspace.bash, lambda: workspace.lost)


@asynccontextmanager
async def open_codebase(pr, patches, calls=None):
    async with AsyncExitStack() as stack:
        codebase, streams = None, source.get()
        try:
            if streams:
                guest = resources("garmrr.agent.tools").joinpath("files.py").read_bytes()
                workspace = await stack.enter_async_context(
                    open_workspace(streams, guest, pr.get("exclude", []), policy().sandbox))
                codebase = hosted(workspace, calls)
            elif found := local(pr, calls):
                repo, read = found
                shell = await stack.enter_async_context(lazy_shell(repo))
                codebase = Codebase(repo.tools(), repo.reads, read, shell)
        except Exception as error:
            print("codebase unavailable", type(error).__name__, flush=True)
        wanted = streams or pr.get("snapshot")
        yield codebase or PatchCodebase(patches, NO_CONTEXT if wanted else None)
