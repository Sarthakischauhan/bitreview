"""Mask credentials in model output. A masked finding is still a finding, so never drop one here."""

import os
import re

MASK = "REDACTED"

# Issued credentials have a fixed prefix and shape. The boundary keeps words like disk-snapshot intact.
ISSUED = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|(?<![A-Za-z0-9_-])(?:"
    r"gh[pousr]_[A-Za-z0-9_.-]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|sk-(?=[A-Za-z_-]*[0-9])[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[abeprs]-[A-Za-z0-9-]{14,})",
    re.S,
)
# Only literal values count. Quoted text qualifies, bare text needs a digit and must not be
# an expression such as os.environ, get_key() or config[0].
ASSIGNED = re.compile(
    r"(?P<name>(?:password|passwd|secret|(?:api|access|private)[_-]?key|(?:access|auth)[_-]?token)['\"]?\s*[:=]\s*)"
    r"(?:(?P<quote>['\"])[^'\"\s]{8,}(?P=quote)|(?=[A-Za-z+/_=-]*[0-9])[A-Za-z0-9+/_=-]{8,}+(?![.(\[]))",
    re.I,
)
HOST = re.compile(r"(?:KEY|SECRET|TOKEN|PASSWORD)$")


def redact(text):
    """Mask this process's own credentials by value, then recognizable ones by shape."""
    held = {v for k, v in os.environ.items() if HOST.search(k) and len(v) >= 12}
    for value in sorted(held, key=len, reverse=True):
        text = text.replace(value, MASK)
    text = ISSUED.sub(MASK, text)
    return ASSIGNED.sub(lambda m: m["name"] + (q := m["quote"] or "") + MASK + q, text)
