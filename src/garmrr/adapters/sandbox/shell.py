"""Commands every sandbox backend shares."""

# Unpack an uploaded archive that holds head/ and base/.
UNPACK = "mkdir -p /tmp/review/head /tmp/review/base && tar -xzf /tmp/revisions.tar.gz -C /tmp/review"

# tail keeps reading, so noisy commands finish with their real exit code and their summary survives.
SCRIPT = r"""timeout -k 1 "$1" bash -c "$2" 2>&1 | tail -c 8000
printf '\nexit=%s\n' ${PIPESTATUS[0]}
"""


def bounded(command, seconds):
    """Return argv that prints the last 8000 bytes of output, then exit=<code>. 124 means timeout."""
    return "bash", "-c", SCRIPT, "review", str(seconds), command
