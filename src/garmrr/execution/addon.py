"""Keep cassette tool names visible before the harness attaches its addons."""

from core_harness import Addon, Tool


class SandboxAddon(Addon):
    name = "garmrr-sandbox"

    def __init__(self, bash):
        self.tool = Tool(bash)

    def attach(self, harness):
        harness.register_tool(self.tool)


class VerificationTools(list):
    def __init__(self, tools, bash):
        self.base = list(tools)
        self.addon = SandboxAddon(bash)
        super().__init__([*self.base, self.addon.tool])
