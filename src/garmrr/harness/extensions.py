"""Harness addons for packaged review skills and private checkpoint journals."""

import asyncio
import os
import re
from functools import lru_cache
from pathlib import Path

from core_harness import Addon, Checkpoint, NullPersistence, PersistenceAddon


@lru_cache
def catalog():
    # Only installed resources can supply instructions. Never resolve a model-provided path.
    root = Path(__file__).parent / "skills"
    return {p.parent.name: p.read_text(encoding="utf-8") for p in root.glob("*/SKILL.md")}


class ReviewSkills(Addon):
    name = "garmrr-skills"

    def __init__(self, data):
        focuses = {risk["focus"] for risk in data["plan"]["risks"]}
        self.instructions = [body for name, body in sorted(catalog().items()) if name in focuses]

    def prompt(self, system):
        return "\n\n".join([system, *self.instructions])

    def attach(self, harness):
        harness.system_prompt = self.prompt(harness.system_prompt)


class CheckpointJournal(NullPersistence):
    """The harness includes conversation and usage in each checkpoint."""

    def __init__(self, directory):
        self.directory = Path(directory)

    def path(self, session_id):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", session_id):
            raise ValueError("Invalid session ID")
        return self.directory / f"{session_id}.checkpoints.jsonl"

    def append(self, checkpoint):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.path(checkpoint.session_id)
        with open(path, "a", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
            stream.write(checkpoint.model_dump_json() + "\n")

    async def save_checkpoint(self, *, checkpoint):
        await asyncio.to_thread(self.append, checkpoint)

    def latest(self, session_id):
        try:
            with self.path(session_id).open(encoding="utf-8") as stream:
                last = None
                for line in stream:
                    if line.endswith("\n"):
                        last = line
                return Checkpoint.model_validate_json(last) if last else None
        except FileNotFoundError:
            return None

    async def load_checkpoint(self, *, session_id):
        return await asyncio.to_thread(self.latest, session_id)

    async def load_conversation(self, *, session_id):
        checkpoint = await self.load_checkpoint(session_id=session_id)
        return checkpoint.messages if checkpoint else []

    async def load_resume(self, *, session_id):
        return await self.load_conversation(session_id=session_id), []


def addons(directory, skills=None):
    result = [skills] if skills else []
    if directory:
        result.append(PersistenceAddon(CheckpointJournal(directory)))
    return result
