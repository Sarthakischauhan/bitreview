"""What the server adds to the settings of the agent: whether it posts, how much it runs at once and where the Worker is."""

import os

from garmrr.agent import settings


class Settings(settings.Settings):
    publish: bool = False
    repo_tools: bool = False
    workers: int = 1
    edge: str | None = None

    @classmethod
    def load(cls):
        worker = os.getenv("COORDINATOR_URL", "")
        return cls(
            **settings.Settings.load().model_dump(),
            publish=os.getenv("PUBLISH") == "true",
            repo_tools=os.getenv("REPO_TOOLS") == "true",
            workers=os.getenv("REVIEW_WORKERS", "1"),
            edge=worker.rstrip("/") if worker.startswith("https://") else None,
        )
