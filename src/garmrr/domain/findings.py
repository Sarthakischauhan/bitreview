"""Turn a diff into comment anchors, and a finding into a comment GitHub will accept."""

import re

from garmrr.domain.sanitize import inert, redact, sanitize

SIDES = {"head": "RIGHT", "base": "LEFT"}
LIMITS = {"title": 200, "explanation": 1000, "fix": 600}


def changes(files):
    """Number every diff row. Anchors map (path, line, side) of a changed line to its hunk's first line."""
    patches, anchors = [], {}
    for file in files:
        path, lines, old, new = file["filename"], [], None, None
        for row in file.get("patch", "").split("\n"):
            match = re.match(r"^@@ -(\d+)[0-9,]* \+(\d+)", row)
            if match:
                old = old_start = int(match[1])
                new = new_start = int(match[2])
            elif new is not None and row.startswith("-"):
                anchors[path, old, "LEFT"] = old_start
                row = f"{old} {row}"
                old += 1
            elif new is not None and row.startswith((" ", "+")):
                if row.startswith("+"):
                    anchors[path, new, "RIGHT"] = new_start
                else:
                    old += 1
                row = f"{new} {row}"
                new += 1
            lines.append(row)
        patches.append([path, lines])
    return patches, anchors


def patch_lines(patches):
    """Source text visible in the numbered patches, keyed by (path, revision, line)."""
    found = {}
    for path, rows in patches:
        for row in rows:
            if match := re.match(r"^(\d+) ([ +-])(.*)", row):
                found[path, "base" if match[2] == "-" else "head", int(match[1])] = match[3]
    return found


def review_input(pr, files):
    patches, anchors = changes(files)
    data = dict(
        title=pr["title"],
        description=(pr.get("body") or "")[:3000],
        patches=patches,
        rules=pr.get("rules", []),
        guidance=pr.get("guidance", {}),
        base_context=pr.get("base_context", {}),
        already_reported=pr.get("prior", []),
        rejected_feedback=pr.get("rejected", []),
    )
    return data, anchors


def summarize(summary):
    if not isinstance(summary, str) or not summary.strip():
        return "Summary unavailable."
    # Mask before cutting so half a credential cannot survive. Escape after so markup stays paired.
    return inert(" ".join(redact(summary).split())[:400])


def comment(finding, anchors, proof=None):
    """Build one inline comment. ValueError explains what the author of the finding must change."""
    path, line, side = finding["path"], finding["line"], SIDES.get(finding.get("side") or "head")
    if side is None:
        raise ValueError('side must be "head" for an added line or "base" for a removed line')
    if type(line) is not int or (path, line, side) not in anchors:
        raise ValueError(f"{path}:{line} is not a changed line. Use an added line, or a removed line with side base")
    if finding["severity"] not in ("high", "medium"):
        raise ValueError("severity must be high or medium")
    text = {}
    for name, limit in LIMITS.items():
        value = finding.get(name)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f"{name} must be 1 to {limit} characters")
        text[name] = sanitize(value.strip())
    result = dict(path=path, line=line, side=side, severity=finding["severity"], proven=proof is not None)
    start = finding.get("start_line")
    if start is not None:
        if side == "LEFT" or type(start) is not int or not anchors[path, line, side] <= start < line:
            raise ValueError("start_line must be earlier than line in the same head hunk")
        result.update(start_line=start, start_side=side)
    title = " ".join(text["title"].split()).rstrip(".")
    body = f"**{title}**\n\n{text['explanation']}\n\n{text['fix']}"
    if proof:
        body += "\n\n" + proof
    if (suggestion := finding.get("suggestion")) is not None:
        first = line if start is None else start
        if side == "LEFT" or line - first >= 20 or not all((path, n, side) in anchors for n in range(first, line + 1)):
            raise ValueError("suggestion may only replace up to 20 added lines, never context")
        if not isinstance(suggestion, str) or len(suggestion) > 2000 or "```" in suggestion:
            raise ValueError("suggestion must be under 2000 characters without code fences")
        if redact(suggestion) != suggestion:
            raise ValueError("suggestion must not contain credentials")
        body += f"\n\n```suggestion\n{suggestion}\n```"
    return dict(result, body=body)


def heading(body):
    return " ".join(body.split("\n", 1)[0].strip("* .").casefold().split())


def rank(comments):
    """High severity first, then reproduced findings."""
    return sorted(comments, key=lambda c: (c["severity"] != "high", not c.get("proven")))
