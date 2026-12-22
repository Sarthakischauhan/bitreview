"""What people can tell garmrr in PR comments, and the hidden markers it leaves in its own."""

import re

# GitHub author associations whose commands, thread replies and dismissals count.
# Slash commands start with the app slug; /garmr is accepted as a typo-friendly alias.
COMMANDS = ("/garmrr", "/garmr", "/bitreview")

# The same commands, as you would say them to a dog.
TRICKS = {"fetch": "review", "sniff": "full", "sit": "pause", "walk": "resume", "speak": "help"}

TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# Replies that dismiss a Garmr finding. A thread reply that is exactly one of these
# gets no answer; a reply that contains one marks the finding rejected.
DISMISS = ("not an issue", "false positive", "won't fix", "wont fix", "ignore")


def commands(comments):
    """Latest review request id, full flag, pause state and help comment ids."""
    request, full, paused, helps = 0, False, False, []
    for c in sorted(comments, key=lambda c: c["id"]):
        words = (c.get("body") or "").split()
        if c.get("author_association") not in TRUSTED or (not words or words[0] not in COMMANDS):
            continue
        kind = " ".join(words[1:]) or "review"
        kind = TRICKS.get(kind, kind)
        if kind in ("review", "full"):
            request, full = c["id"], kind == "full"
        elif kind in ("pause", "resume"):
            paused = kind == "pause"
        elif kind == "help":
            helps.append(c["id"])
    return request, full, paused, helps


def review_markers(bodies):
    """(commit, request) of every review already posted, oldest first."""
    found = [re.search(r"<!-- (?:garmrr|bitreview):([0-9a-f]+):(\d+) -->", body) for body in bodies]
    return [(m[1], int(m[2])) for m in found if m]


def helped(bodies):
    return {int(i) for body in bodies for i in re.findall(r"<!-- garmrr-help:(\d+) -->", body)}
