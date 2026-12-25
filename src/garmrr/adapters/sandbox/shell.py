"""The command wrapper every sandbox uses."""

HALF = 15000

# tail keeps reading, so noisy commands finish with their real exit code and their summary survives.
SCRIPT = r"""timeout -k 1 "$1" bash -c "$2" 2>&1 | {
  head -c "$3"
  rest=$(mktemp)
  tail -c "$3" > "$rest"
  [ "$(wc -c < "$rest")" -lt "$3" ] || printf '\n[the middle of the output is left out]\n'
  cat "$rest"
  rm -f "$rest"
}
printf '\nexit=%s\n' ${PIPESTATUS[0]}
"""


def bounded(command, seconds):
    """Return argv that prints the first and last 15,000 bytes of output, then exit=<code>. 124 means timeout."""
    return "bash", "-c", SCRIPT, "review", str(seconds), command, str(HALF)
