"""Let the reviewer ask other profiles for help, within the limits of the review."""

import time

from core_harness import ChildConfig, CompactionAddon, SubagentAddon, Tool

from garmrr.agent.addons.journal import Journal
from garmrr.agent.addons.trace import Trace
from garmrr.agent.prompts import HELPER
from garmrr.settings import Settings, policy

# Only the reviewer reports and hands in. Helpers cannot start helpers.
OWN = ("spawn_agent", "report", "finish")


class Subagents(SubagentAddon):
    """Symphony runs the child. This says who it can be and how long it may take, and keeps what it used."""

    def __init__(self, profiles, files, seconds=None):
        super().__init__(exclude_tools=OWN)
        self.profiles = {profile.name: profile for profile in profiles}
        self.files = "\n".join(f"- {file['filename']}" for file in files)
        self.deadline = None if seconds is None else time.monotonic() + seconds
        self.left = policy().subagents
        self.sessions = []

    def build_child(self, parent, identity, *, config):
        child = super().build_child(parent, identity, config=config)
        # Symphony starts children without limits. Half of the time that is left keeps some for the reviewer.
        seconds = None if self.deadline is None else max(1, (self.deadline - time.monotonic()) / 2)
        child.limits = parent.limits.model_copy(update={"max_runtime_seconds": seconds})
        child.max_turns = parent.max_turns
        child.reasoning_effort = self.profiles[identity.label].effort or parent.reasoning_effort
        return child

    def make_spawn_tool(self, harness):
        async def spawn_agent(profile=None, task=None):
            who = self.profiles.get(profile)
            if who is None:
                return f"error: profile must be one of {', '.join(self.profiles)}"
            if not isinstance(task, str) or not task.strip():
                return "error: task must not be empty"
            if self.left == 0:
                return "error: no helpers left for this review. Finish it yourself"
            if self.left is not None:
                self.left -= 1
            started, trace = time.monotonic(), Trace(who.name)
            try:
                result = await self.spawn(harness, f"{task}\n\nChanged files:\n{self.files}", label=who.name, config=ChildConfig(
                    model_id=policy().allowed(who.model), system_prompt=who.introduce(HELPER),
                    tool_names=None if who.tools is None else (*who.tools, "read_diff"),
                    # The registry is shared, so Watchdog already guards it.
                    addon_factory=lambda _: [trace, CompactionAddon(), Journal(Settings.load().session_dir)]))
            finally:  # One that ran out of time was paid for too.
                self.sessions.append(dict(profile=who.name, usage=trace.used, elapsed=round(time.monotonic() - started, 3)))
            return result.output_text or "error: the helper said nothing"

        roster = "\n".join(f"- {profile.name}: {profile.description}" for profile in self.profiles.values())
        return Tool(spawn_agent, name="spawn_agent", parallel=True, description=(
            "Ask another agent for help and wait for its answer. It has its own context, works in the same checkout and knows "
            "only what you write in task. Ask several in one turn to run them side by side. Most reviews need none. "
            f"Check what matters in an answer before you rely on it. Profiles:\n{roster}"
        ), parameters={"type": "object", "required": ["profile", "task"], "properties": {
            "profile": {"type": "string", "enum": list(self.profiles)},
            "task": {"type": "string", "description": "The question, with the paths, lines and facts needed to answer it"},
        }})
