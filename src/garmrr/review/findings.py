"""Findings shared by every review path: diff anchors, sanitizing and publishable comments."""

import re

UNSAFE = re.compile(r"@|://|www\.|[<>]|\]\(", re.I)


def changes(files):
    patches = []
    anchors = set()
    for file in files:
        path = file["filename"]
        lines = []
        number = None
        for row in file.get("patch", "").split("\n"):
            match = re.match(r"^@@ -[0-9,]+ \+(\d+)", row)
            if match:
                number = int(match[1])
            elif number is not None and row.startswith((" ", "+")):
                if row.startswith("+"):
                    anchors.add((path, number))
                row = f"{number} {row}"
                number += 1
            lines.append(row)
        patches.append([path, lines])
    return patches, anchors


def summarize(summary):
    if not isinstance(summary, str) or not summary.strip() or UNSAFE.search(summary):
        summary = "Summary unavailable."
    return " ".join(summary.split())[:400]


def publishable(items, pr, anchors, proposed, suppressed=None):
    """Turn findings into inline comments on proposed added lines, deduplicated by location and text."""
    suppressed = [] if suppressed is None else suppressed
    comments = []
    seen = set()
    allowed = anchors & {(p, line) for p, _, line in proposed}
    for item in items:
        key = item["path"], item["line"]

        def skip(reason, key=key):
            suppressed.append(dict(path=key[0], line=key[1], reason=reason))

        if pr.get("min_severity") == "high" and item.get("severity") != "high":
            skip("min_severity")
            continue
        body = item["body"]
        if key in allowed and type(key[1]) is int and isinstance(body, str) and 0 < len(body.strip()) <= 1200:
            if UNSAFE.search(body):
                skip("unsafe_body")
                continue
            identity = (key, body.strip())
            if identity in seen:
                skip("duplicate")
                continue
            seen.add(identity)
            severity = "High" if item.get("severity") == "high" else "Medium"
            body = f"**{severity}** · {body.strip()}"
            comment = dict(path=key[0], line=key[1], side="RIGHT")
            fix, start = item.get("suggestion"), item.get("start_line")
            if start is not None and not (
                type(start) is int
                and 0 < key[1] - start < 20
                and (key[0], start, key[1]) in proposed
                and all((key[0], n) in anchors for n in range(start, key[1]))
            ):
                fix = None
            if isinstance(fix, str) and len(fix) <= 2000 and "```" not in fix:
                body += f"\n\n```suggestion\n{fix}\n```"
                if start is not None:
                    comment.update(start_line=start, start_side="RIGHT")
            comments.append(dict(comment, body=body))
        else:
            skip("invalid_anchor" if key not in allowed else "invalid_body")
    return comments


def locations(findings):
    return {(f["path"], s if type(s := f.get("start_line")) is int else None, f["line"]) for f in findings}
