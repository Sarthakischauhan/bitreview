"""Review entry points: diff-only review, the tools pipeline switch, publishing rules and answers."""

import json
import re
from pathlib import Path

from bitreview.agent import investigation
from bitreview.agent.prompts import ANSWER, POLICY

UNSAFE = re.compile(r"@|://|www\.|[<>]|\]\(", re.I)
NO_CONTEXT = "Repository context unavailable; reviewed patches only."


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


async def session(model, system, data, tools=(), limits=None, stage="ask"):
    from bitreview.agent.session import complete

    return await complete(model, system, data, tools, limits, stage)


async def run(model, system, data, tools=(), limits=None, stage="ask"):
    return (await session(model, system, data, tools, limits, stage))["output_text"]


async def ask(model, task, data):
    output = json.loads(await run(model, POLICY + "\n" + task, data))
    findings = output["findings"]
    if not isinstance(findings, list) or len(findings) > 3:
        raise ValueError("Invalid findings")
    return output


def summarize(summary):
    if not isinstance(summary, str) or not summary.strip() or UNSAFE.search(summary):
        summary = "Summary unavailable."
    return " ".join(summary.split())[:400]


def publishable(items, pr, anchors, proposed):
    """Turn findings into inline comments on proposed added lines, one per line."""
    comments = []
    allowed = anchors & {(p, line) for p, _, line in proposed}
    for item in items:
        key = item["path"], item["line"]
        if pr.get("min_severity") == "high" and item.get("severity") != "high":
            continue
        body = item["body"]
        if (
            key in allowed
            and type(key[1]) is int
            and isinstance(body, str)
            and 0 < len(body.strip()) <= 1200
        ):
            if UNSAFE.search(body):
                continue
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
            allowed.remove(key)
    return comments


def locations(findings):
    return {
        (f["path"], s if type(s := f.get("start_line")) is int else None, f["line"])
        for f in findings
    }


async def diff_review(model, pr, data, anchors):
    result = await ask(model, "Identify changed behavior and concrete defects.", data)
    report = {"summary": summarize(result["summary"]), "comments": []}
    candidates = result["findings"]
    if not candidates or not anchors:
        return report
    verified = await ask(
        model,
        "Try to disprove each candidate. Return only surviving defects at their original locations.",
        dict(data, candidates=candidates),
    )
    report["comments"] = publishable(
        verified["findings"], pr, anchors, locations(candidates)
    )
    return report


def repository(pr):
    """Return a RepoTools factory for the PR snapshot, or None to review patches only."""
    snapshot = pr.get("snapshot")
    if not isinstance(snapshot, dict):
        return None
    try:
        from bitreview.tools.repository import RepoTools, resolve

        head = resolve(snapshot.get("head"))
        base, history = (
            resolve(snapshot[k]) if snapshot.get(k) else None for k in ("base", "history")
        )
    except Exception:
        return None
    if head is None or not Path(head).is_dir():
        return None
    exclude = tuple(p for p in pr.get("exclude") or () if isinstance(p, str))
    return lambda calls: RepoTools(
        head, base, exclude=exclude, max_calls=calls, history=history
    )


async def review(model, pr, files):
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
    if len(json.dumps(data)) > 180000:
        raise ValueError("Patch exceeds budget")
    if make := repository(pr):
        try:
            return await investigation.investigate(model, pr, data, anchors, make)
        except Exception as error:
            print("investigation unavailable", type(error).__name__, flush=True)
    report = await diff_review(model, pr, data, anchors)
    report["coverage"] = {"mode": "diff"}
    if pr.get("snapshot"):
        report["coverage"]["warning"] = NO_CONTEXT
    return report


async def answer(model, payload):
    data = {k: payload.get(k) for k in ("title", "path", "diff_hunk", "question")}
    data["thread"] = payload.get("thread", [])[:8]
    text = await run(model, ANSWER, data)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty answer")
    return {"answer": text.strip()[:1200]}
