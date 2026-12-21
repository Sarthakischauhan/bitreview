"""Review entry points: diff-only review, the tools pipeline switch, publishing rules and answers."""

import json
from pathlib import Path

from garmrr.agent.prompts import ANSWER, POLICY
from garmrr.settings import policy
from garmrr.agent.runtime import StageCancelled
from garmrr.review import investigation
from garmrr.review.findings import UNSAFE, changes, locations, publishable, summarize  # noqa: F401

NO_CONTEXT = "Repository context unavailable; reviewed patches only."


async def session(model, system, data, tools=(), limits=None, stage="ask"):
    from garmrr.agent.session import complete

    return await complete(model, system, data, tools, limits, stage)


async def run(model, system, data, tools=(), limits=None, stage="ask"):
    return (await session(model, system, data, tools, limits, stage))["output_text"]


async def ask(model, task, data):
    output = json.loads(await run(model, POLICY + "\n" + task, data))
    findings = output["findings"]
    if not isinstance(findings, list):
        raise ValueError("Invalid findings")
    return output


async def diff_review(model, pr, data, anchors):
    result = await ask(model, "Identify changed behavior and concrete defects.", data)
    report = {"summary": summarize(result["summary"]), "comments": []}
    candidates = result["findings"]
    report.update(detected=len(candidates), verified=0, suppressed=[], rejected=[])
    if not candidates or not anchors:
        return report
    verified = await ask(
        model,
        "Try to disprove each candidate. Return only surviving defects at their original locations. Preserve start_line when present.",
        dict(data, candidates=candidates),
    )
    report["verified"] = len(verified["findings"])
    proposed = locations(candidates)
    ranges = {}
    for path, start, end in proposed:
        ranges.setdefault((path, end), set()).add(start)
    survivors = []
    for item in verified["findings"]:
        starts = ranges.get((item["path"], item["line"]), set())
        if "start_line" not in item and len(starts) == 1 and None not in starts:
            item = dict(item, start_line=next(iter(starts)))
            # A single-line edit cannot safely replace the restored block.
            item.pop("suggestion", None)
        survivors.append(item)
    kept = locations(survivors)
    report["rejected"] = [
        dict(path=p, line=n, verdict="unconfirmed", reason="Not returned by verifier")
        for p, start, n in proposed - kept
    ]
    report["comments"] = publishable(
        survivors, pr, anchors, proposed, report["suppressed"]
    )
    return report


def repository(pr):
    """Return a RepoTools factory for the PR snapshot, or None to review patches only."""
    snapshot = pr.get("snapshot")
    if not isinstance(snapshot, dict):
        return None
    try:
        from garmrr.tools.repository import RepoTools, resolve

        head = resolve(snapshot.get("head"))
        base, history = (resolve(snapshot[k]) if snapshot.get(k) else None for k in ("base", "history"))
    except Exception:
        return None
    if head is None or not Path(head).is_dir():
        return None
    exclude = tuple(p for p in pr.get("exclude") or () if isinstance(p, str))
    budget = policy()
    return lambda calls: RepoTools(
        head, base, exclude=exclude, max_calls=calls, max_bytes=budget.repository_bytes,
        output_bytes=budget.tool_output_bytes, history=history,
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
    if policy().request_chars is not None and len(json.dumps(data)) > policy().request_chars:
        raise ValueError("Patch exceeds budget")
    if make := repository(pr):
        try:
            return await investigation.investigate(model, pr, data, anchors, make)
        except StageCancelled:
            raise
        except Exception as error:
            if isinstance(error, ExceptionGroup) and error.subgroup(StageCancelled):
                raise StageCancelled("investigate") from None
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
