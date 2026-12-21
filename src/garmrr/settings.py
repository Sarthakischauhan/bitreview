"""Process-local runtime settings, independent of repository-controlled policy."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, PositiveFloat, PositiveInt


class Settings(BaseModel):
    model: str = "openai:gpt-5.4-mini"
    specialists: int = Field(default=1, ge=1)
    backend: str = Field(default="snapshot", pattern="^(snapshot|docker|e2b|sprites)$")
    session_dir: Path | None = None
    skills: bool = False

    @classmethod
    def load(cls):
        return cls(
            model=os.getenv("REVIEW_MODEL", "openai:gpt-5.4-mini"),
            specialists=os.getenv("REVIEW_SPECIALISTS") or policy().specialists,
            backend=os.getenv("EXECUTION_BACKEND", "snapshot"),
            session_dir=os.getenv("SESSION_DIR") or None,
            skills=os.getenv("REVIEW_SKILLS", "false"),
        )

    def stage_model(self, stage, default):
        return os.getenv("REVIEW_MODEL_" + stage.upper()) or default


class StrictConfig(BaseModel, extra="forbid", strict=True, allow_inf_nan=False):
    pass


class Budget(StrictConfig):
    max_turns: PositiveInt | None = None
    max_tool_calls: PositiveInt | None = None
    max_tokens: PositiveInt | None = None
    max_runtime_seconds: PositiveFloat | None = None
    tool_result_max_chars: PositiveInt | None = 32000
    max_parallel_tool_calls: PositiveInt = 3


class Worker(StrictConfig):
    patch_chars: PositiveInt | None = 42000
    batches: PositiveInt | None = None
    context_files: PositiveInt | None = 5


class Server(StrictConfig):
    max_concurrent_runs: PositiveInt | None = 8
    max_outstanding_runs: PositiveInt | None = None
    max_finished_runs: PositiveInt = 16


class Sandbox(StrictConfig):
    commands: PositiveInt | None = None
    lifetime_seconds: PositiveInt = 120
    command_seconds: PositiveInt = 8


class RunPolicy(StrictConfig):
    defaults: Budget = Budget()
    stages: dict[Literal["plan", "investigate", "verify", "ask"], Budget] = {}
    worker: Worker = Worker()
    server: Server = Server()
    sandbox: Sandbox = Sandbox()
    specialists: PositiveInt = 1
    repository_bytes: PositiveInt | None = None
    tool_output_bytes: PositiveInt | None = 32000
    request_chars: PositiveInt | None = None
    agent_read_timeout: PositiveFloat | None = None

    def limits(self, stage):
        override = self.stages.get(stage)
        values = self.defaults.model_dump()
        if override:
            values.update(override.model_dump(exclude_unset=True))
        return values


@lru_cache(maxsize=8)
def read_policy(path):
    return RunPolicy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def policy():
    source = os.getenv("GARMRR_RUN_CONFIG")
    return read_policy(Path(source) if source else Path(__file__).with_name("runs.yaml"))


def embedded():
    return os.getenv("GARMRR_IN_PROCESS") == "true"
