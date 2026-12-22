"""Findings shared by every review path: diff anchors, sanitizing and publishable comments."""

import re

UNSAFE = re.compile(r"@|://|www\.|[<>]|\]\(", re.I)


SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-|AKIA|xox[baprs]-)[a-zA-Z0-9_-]{14,}"
    r"|(?:password|api[_-]?key|access[_-]?token)\s*[:=]\s*['\"]?[^\s'\"]{8,}", re.I
)


def changes(files):
    patches = []
    anchors = {}  # Added endpoint -> first visible RIGHT line in its hunk
    for file in files:
        path = file["filename"]
        lines = []
        number = None
        for row in file.get("patch", "").split("\n"):
            match = re.match(r"^@@ -[0-9,]+ \+(\d+)", row)
            if match:
                hunk_start = number = int(match[1])
            elif number is not None and row.startswith((" ", "+")):
                if row.startswith("+"):
                    anchors[path, number] = hunk_start
                row = f"{number} {row}"
                number += 1
            lines.append(row)
        patches.append([path, lines])
    return patches, anchors


def summarize(summary):
    if not isinstance(summary, str) or not summary.strip() or UNSAFE.search(summary) or SECRET.search(summary):
        summary = "Summary unavailable."
    return " ".join(summary.split())[:400]


def publishable(items, pr, anchors, proposed, suppressed=None, *, legacy_render=None):
    """Turn findings into inline comments on proposed added lines, deduplicated by location and text."""
    suppressed = [] if suppressed is None else suppressed
    comments = []
    seen = set()
    allowed = anchors.keys() & {(p, line) for p, _, line in proposed}
    for item in items:
        key = item["path"], item["line"]

        def skip(reason, key=key):
            suppressed.append(dict(path=key[0], line=key[1], reason=reason))

        if pr.get("min_severity") == "high" and item.get("severity") != "high":
            skip("min_severity")
            continue
        body = item["body"]
        if key in allowed and type(key[1]) is int and isinstance(body, str) and 0 < len(body.strip()) <= 1200:
            if UNSAFE.search(body) or SECRET.search(body):
                skip("unsafe_body")
                continue
            identity = (key, body.strip())
            if identity in seen:
                skip("duplicate")
                continue
            seen.add(identity)
            body = body.strip()
            comment = dict(path=key[0], line=key[1], side="RIGHT")
            if item.get("severity") in ("high", "medium"):
                comment["severity"] = item["severity"]
            fix, start = item.get("suggestion"), item.get("start_line")
            if start is not None:
                if (type(start) is int and 0 < start < key[1] and anchors[key] <= start
                        and (key[0], start, key[1]) in proposed):
                    comment.update(start_line=start, start_side="RIGHT")
                    # Never replace unchanged context or expand the existing edit budget.
                    if key[1] - start >= 20 or not all((key[0], n) in anchors for n in range(start, key[1])):
                        fix = None
                else:
                    fix = None
            if isinstance(fix, str) and len(fix) <= 2000 and "```" not in fix and not SECRET.search(fix):
                body += f"\n\n```suggestion\n{fix}\n```"
            if legacy_render:
                comment["legacy_body"] = legacy_render(item) + body[len(item["body"].strip()):]
            comments.append(dict(comment, body=body))
        else:
            skip("invalid_anchor" if key not in allowed else "invalid_body")
    return comments


def locations(findings):
    return {(f["path"], s if type(s := f.get("start_line")) is int else None, f["line"]) for f in findings}


def review_input(pr, files):
    patches, anchors = changes(files)

    data = dict(
        rules=pr.get("rules", []),
        guidance=pr.get("guidance", {}),
        base_context=pr.get("base_context", {}),
        title=pr["title"],
        description=(pr.get("body") or "")[:3000],
        patches=patches,
        rejected_feedback=pr.get("rejected", []),
    )
    return data, anchors
