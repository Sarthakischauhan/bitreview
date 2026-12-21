"""Process-local runtime settings, independent of repository-controlled policy."""

import os
from pathlib import Path

from pydantic import BaseModel, Field


class Settings(BaseModel):
    model: str = "openai:gpt-5.4-mini"
    specialists: int = Field(default=1, ge=1, le=4)
    backend: str = Field(default="snapshot", pattern="^(snapshot|e2b)$")
    session_dir: Path | None = None
    skills: bool = False

    @classmethod
    def load(cls):
        return cls(
            model=os.getenv("REVIEW_MODEL", "openai:gpt-5.4-mini"),
            specialists=os.getenv("REVIEW_SPECIALISTS", "1"),
            backend=os.getenv("EXECUTION_BACKEND", "snapshot"),
            session_dir=os.getenv("SESSION_DIR") or None,
            skills=os.getenv("REVIEW_SKILLS", "false"),
        )

    def stage_model(self, stage, default):
        return os.getenv("REVIEW_MODEL_" + stage.upper()) or default
