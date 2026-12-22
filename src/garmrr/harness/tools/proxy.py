"""Reuse the normal tool schemas and dispatch only allowlisted calls to the guest."""

import asyncio
import json

from garmrr.harness.tools.repository import RepoTools


class Proxy:
    def __init__(self, workspace, calls, budget):
        self.workspace = workspace
        self.calls = calls
        self.remaining = budget.repository_bytes
        self.output = budget.tool_output_bytes
        self.log, self.reads = [], set()
        self.lock = asyncio.Lock()

    def tools(self):
        return RepoTools(".").tools(wrap=self.wrap)

    def wrap(self, name):
        async def invoke(**args):
            async with self.lock:
                if self.calls == 0 or self.remaining == 0:
                    return "Repository tool budget exhausted"
                if self.calls is not None:
                    self.calls -= 1
                limit = min((v for v in (self.remaining, self.output) if v is not None), default=None)
                result = json.loads(await self.workspace.call(name, args=args, output_bytes=limit))
                text = result["text"]
                if self.remaining is not None:
                    text = text.encode()[:self.remaining].decode(errors="ignore")
                    self.remaining -= len(text.encode())
                self.reads.update(result["reads"])
                self.log.append({"tool": name, "bytes": len(text.encode())})
                return text
        return invoke
