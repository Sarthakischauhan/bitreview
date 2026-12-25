"""One piece of work from the queue."""

from typing import Literal, NamedTuple


class Job(NamedTuple):
    installation: int
    repo: str  # owner/name
    number: int
    kind: Literal["review", "chat", "recount"]
