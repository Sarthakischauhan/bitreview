"""Who an agent is: a named YAML file with instructions and, if wanted, a model, an effort and the tools it may use.

The same fields as a Symphony agent profile, plus description and effort.
"""

import re
from dataclasses import dataclass

import yaml

FOLDER = ".agents/profiles"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
EFFORTS = {"minimal", "low", "medium", "high", "xhigh"}
TOOLS = {"bash", "read_file", "search_code", "git_history", "read_diff", "spawn_agent"}
FIELDS = {"name", "description", "instructions", "model", "effort", "tools"}
INSTRUCTIONS, DESCRIPTION = 20_000, 300


@dataclass(frozen=True)
class Profile:
    name: str
    instructions: str
    description: str
    model: str | None = None
    effort: str | None = None
    tools: tuple[str, ...] | None = None  # None means every tool that this kind of agent has.

    def allows(self, tool):
        return self.tools is None or tool in self.tools

    def introduce(self, rules):
        """A system prompt. The rules come last, because a repository can write the profile but not the rules."""
        return f"{self.instructions}\n\n# The job\n\n{rules}"


def parse(name, text):
    """Read one profile. ValueError says what is wrong with it."""
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError):
        raise ValueError("it is not valid YAML") from None
    if not NAME.fullmatch(name):
        raise ValueError("its name may only have letters, digits, - and _")
    if not isinstance(data, dict):
        raise ValueError("it must be a mapping")
    if unknown := {str(key) for key in data} - FIELDS:
        raise ValueError(f"it has {'an unknown field' if len(unknown) == 1 else 'unknown fields'}")
    if data.get("name", name) != name:
        raise ValueError("its name must match the file name")
    words = {key: data.get(key) or "" for key in ("instructions", "description", "model")}
    if not all(isinstance(value, str) for value in words.values()):
        raise ValueError("instructions, description and model must be text")
    words = {key: value.strip() for key, value in words.items()}
    if not 0 < len(words["instructions"]) <= INSTRUCTIONS:
        raise ValueError(f"instructions must be 1 to {INSTRUCTIONS} characters")
    # A profile written for Symphony has no description, and its first line usually says as much.
    description = words["description"] or words["instructions"].split("\n", 1)[0]
    effort, tools = data.get("effort"), data.get("tools")
    if effort is not None and not (isinstance(effort, str) and effort in EFFORTS):
        raise ValueError("effort must be minimal, low, medium, high or xhigh")
    if tools is not None and not (isinstance(tools, list) and all(isinstance(tool, str) for tool in tools)):
        raise ValueError("tools must be a list of names")
    if tools and not TOOLS.issuperset(tools):
        raise ValueError(f"tools may only name {', '.join(sorted(TOOLS))}")
    return Profile(name, words["instructions"], " ".join(description.split())[:DESCRIPTION], words["model"] or None, effort,
                   None if tools is None else tuple(tools))
