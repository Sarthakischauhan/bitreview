"""What people can tell garmrr in PR comments, and the hidden markers it leaves in its own."""

import re

# /garmr is a typo-friendly alias.
COMMANDS = ("/garmrr", "/garmr")

# The same commands, as you would say them to a dog.
TRICKS = {"fetch": "review", "sniff": "full", "sit": "pause", "walk": "resume", "speak": "help"}

# GitHub author associations whose commands, thread replies and dismissals count.
TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# Replies that dismiss a Garmr finding. A thread reply that is exactly one of these
# gets no answer; a reply that contains one marks the finding rejected.
DISMISS = ("not an issue", "false positive", "won't fix", "wont fix", "ignore")


def is_command(body):
    return (body or "").split()[:1] in [[name] for name in COMMANDS]


def accepted(comments):
    """Comments that are a command from someone garmrr listens to, oldest first."""
    said = (c for c in comments if c.get("author_association") in TRUSTED and is_command(c.get("body")))
    return sorted(said, key=lambda c: (c.get("created_at") or "", c["id"]))


def commands(comments):
    """Latest review request id, full flag, pause state and help comment ids.

    /garmrr followed by anything else asks for a review. See focus for those words.
    """
    request, full, paused, helps = 0, False, False, []
    for c in accepted(comments):
        word = " ".join(c["body"].split()[1:2]).lower().strip(".,!?:")
        kind = TRICKS.get(word, word)
        if kind in ("pause", "resume"):
            paused = kind == "pause"
        elif kind == "help":
            helps.append(c["id"])
        else:
            request, full = c["id"], kind == "full"
    return request, full, paused, helps


def focus(body):
    """What someone asked a review to look at: "/garmrr full check the cache" is "check the cache"."""
    words = body.split()[1:]
    if words and (word := words[0].lower().strip(".,!?:")) and TRICKS.get(word, word) in ("review", "full"):
        words = words[1:]
    return " ".join(words)[:500]


def review_markers(bodies):
    """(commit, request) of every review already posted, oldest first."""
    found = [re.search(r"<!-- garmrr:([0-9a-f]+):(\d+) -->", body) for body in bodies]
    return [(m[1], int(m[2])) for m in found if m]


def helped(bodies):
    return {int(i) for body in bodies for i in re.findall(r"<!-- garmrr-help:(\d+) -->", body)}
