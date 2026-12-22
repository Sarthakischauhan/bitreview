"""Optional private checkpoint journals for Symphony sessions."""

import asyncio
import os
import re
from pathlib import Path

from core_harness import Checkpoint, NullPersistence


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
