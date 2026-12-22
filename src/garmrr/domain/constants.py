"""GitHub command and feedback policy shared across the webhook and worker."""

# GitHub author associations whose commands, thread replies and dismissals count.
# Slash commands start with the app slug; /garmr is accepted as a typo-friendly alias.
COMMANDS = ("/garmrr", "/garmr", "/bitreview")

TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# Replies that dismiss a Garmr finding. A thread reply that is exactly one of these
# gets no answer; a reply that contains one marks the finding rejected.
DISMISS = ("not an issue", "false positive", "won't fix", "wont fix", "ignore")
