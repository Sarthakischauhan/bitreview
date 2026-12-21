"""Validated JSON boundary between the GitHub worker and the review service."""

from typing import Literal

from pydantic import BaseModel, Field


class Patch(BaseModel):
    filename: str
    patch: str


class ReviewRequest(BaseModel):
    title: str
    body: str | None = None
    files: list[Patch]
    rules: list[str] = []
    guidance: dict[str, str] = {}
    min_severity: Literal["medium", "high"] = "medium"
    base_context: dict[str, dict] = {}
    prior: list[dict] = []
    rejected: list[str] = []
    snapshot: dict[str, str | None] | None = None
    exclude: list[str] = []
    review_id: str = Field(default="", max_length=64, pattern="^[0-9a-f]*$")


class InlineComment(BaseModel):
    path: str
    line: int = Field(gt=0)
    side: Literal["RIGHT"]
    body: str
    legacy_body: str | None = None
    severity: Literal["high", "medium"] | None = None
    start_line: int | None = None
    start_side: Literal["RIGHT"] | None = None


class ReviewResult(BaseModel):
    summary: str
    comments: list[InlineComment]
    coverage: dict = {}
    detected: int = 0
    verified: int = 0
    rejected: list[dict] = []
    investigated: list[dict] = []
    suppressed: list[dict] = []
    stages: list[dict] = []


class ThreadMessage(BaseModel):
    role: Literal["reviewer", "user"] = "user"
    body: str = ""


class AnswerRequest(BaseModel):
    title: str
    path: str | None = None
    diff_hunk: str = ""
    question: str
    thread: list[ThreadMessage] = Field(default_factory=list)


class AnswerResult(BaseModel):
    answer: str
