"""Whether a pull request looks safe to merge. Fixed rules decide, the model only supplies findings."""

import re

from garmrr.models.commands import TRUSTED

# Left in a review that covered every changed file, so an incremental review can build on it.
COMPLETE = "<!-- garmrr-complete -->"
EVENTS = {"safe": ("approve", "APPROVE"), "block": ("block", "REQUEST_CHANGES")}


def decide(severities, complete):
    """severities is None when earlier findings could not be read, and holds None for an unknown severity."""
    if "high" in (severities or ()):
        return "block"
    if severities is None or None in severities or not (complete or severities):
        return "unsure"
    return "call" if severities else "safe"


def event(verdict, config, pr):
    """The kind of GitHub review to post. Approving or blocking is off until .garmrr.json turns it on."""
    setting, name = EVENTS.get(verdict, (None, "COMMENT"))
    if not config.get(setting) or (name == "APPROVE" and pr.get("author_association") not in TRUSTED):
        return "COMMENT"
    return name


def completed(bodies):
    """Commits whose review covered the whole pull request."""
    return {m[1] for body in bodies if COMPLETE in body and (m := re.search(r"<!-- garmrr:([0-9a-f]+):", body))}
