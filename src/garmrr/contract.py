"""Constants and payload shapes shared by the GitHub worker and the agent.

Both sides import from here and never from each other: the worker calls the agent only
over HTTP. The TypedDicts document the JSON bodies of the agent's /review and /answer
endpoints. Nothing validates them at runtime.
"""

from typing import NotRequired, TypedDict

# GitHub author associations whose commands, thread replies and dismissals count.
# Slash commands start with the app slug; /garmr is accepted as a typo-friendly alias.
COMMANDS = ("/garmrr", "/garmr", "/bitreview")

TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# Replies that dismiss a Garmr finding. A thread reply that is exactly one of these
# gets no answer; a reply that contains one marks the finding rejected.
DISMISS = ("not an issue", "false positive", "won't fix", "wont fix", "ignore")


class PatchFile(TypedDict):
    filename: str
    patch: str


class BaseContext(TypedDict):
    start: int
    text: str


class Snapshot(TypedDict):
    """Snapshot ids relative to SNAPSHOT_ROOT, prepared by the worker."""

    base: str
    head: str
    history: str


class ReviewRequest(TypedDict):
    """POST /review: one batch of a pull request."""

    title: str
    body: str | None
    files: list[PatchFile]
    rules: list[str]
    guidance: dict[str, str]
    min_severity: str  # "medium" or "high"
    base_context: dict[str, BaseContext]
    rejected: list[str]
    snapshot: Snapshot | None
    exclude: list[str]


class Comment(TypedDict):
    """An inline review comment, ready for GitHub's create review API."""

    path: str
    line: int
    side: str  # "RIGHT"
    body: str
    start_line: NotRequired[int]
    start_side: NotRequired[str]


class Coverage(TypedDict):
    mode: str  # "diff" or "tools"
    warning: NotRequired[str]
    tool_calls: NotRequired[int]
    files_read: NotRequired[int]


class Rejection(TypedDict):
    path: str | None
    line: int | None
    verdict: str
    reason: str


class Investigated(TypedDict):
    hypothesis: str
    outcome: str


class ReviewReport(TypedDict):
    """Response of POST /review. rejected and investigated come only from tools mode."""

    summary: str
    comments: list[Comment]
    coverage: Coverage
    rejected: NotRequired[list[Rejection]]
    investigated: NotRequired[list[Investigated]]


class ThreadMessage(TypedDict):
    role: str  # "reviewer" or "user"
    body: str


class AnswerRequest(TypedDict):
    """POST /answer: a reply to one of Garmr's inline comments."""

    question: str
    thread: list[ThreadMessage]
    path: str | None
    diff_hunk: str
    title: str


class AnswerReport(TypedDict):
    answer: str
