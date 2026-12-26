"""The agent. It reviews a list of patches on its own, without the server: `await review_files({"title": ...}, files)`."""

from garmrr.agent.agent import OutOfQuota, answer, review
from garmrr.agent.session import review_files, select
from garmrr.agent.version import VERSION

__all__ = ["VERSION", "OutOfQuota", "answer", "review", "review_files", "select"]
