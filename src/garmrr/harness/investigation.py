"""Plan, investigate and verify findings with repository tools, then keep supported ones."""

import asyncio
import json

from garmrr.harness import session
from garmrr.harness.prompts import INVESTIGATE, PLAN, VERIFY
from garmrr.harness.tools.verification import verification_tools
from garmrr.review.findings import locations, publishable, summarize
from garmrr.review.ranking import rank
from garmrr.settings import Settings, policy

FOCUS = {"correctness", "regression", "concurrency", "performance", "api", "tests"}
VERDICTS = {"supported", "refuted", "insufficient_evidence", "pre_existing", "duplicate"}
FIELDS = ("root_cause", "trigger", "expected", "actual", "impact", "fix")


def parse(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json")
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Expected an object")
    return value


def words(value, limit=600):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected text")
    return " ".join(value.split())[:limit]


def rows(raw, name):
    value = raw.get(name, [])
    if not isinstance(value, list):
        raise ValueError(name)
    return [v for v in value if isinstance(v, dict)]


def valid(build, items):
    kept = []
    for item in items if isinstance(items, list) else ():
        try:
            kept.append(build(item))
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
    return kept


def check_plan(raw):
    return {
        "intent": words(raw.get("intent"), 400),
        "changed_symbols": valid(
            lambda s: {k: words(s[k], 300) for k in ("path", "name", "kind", "change")},
            rows(raw, "changed_symbols"),
        ),
        "invariants": valid(
            lambda i: {
                "text": words(i["text"]),
                "source": "documented" if i.get("source") == "documented" else "inferred",
                "evidence": words(i.get("evidence") or "none", 300),
            },
            rows(raw, "invariants"),
        ),
        "risks": valid(
            lambda r: {
                "hypothesis": words(r["hypothesis"]),
                "hunks": [h for h in r.get("hunks") or () if isinstance(h, str)],
                "focus": r["focus"] if r.get("focus") in FOCUS else "correctness",
            },
            rows(raw, "risks"),
        ),
    }


def evidence(e):
    if e["revision"] not in ("head", "base") or type(e["line"]) is not int:
        raise ValueError("evidence")
    return dict(
        path=words(e["path"], 300),
        revision=e["revision"],
        line=e["line"],
        why=words(e["why"], 300),
    )


def candidate(c, anchors):
    key = c["path"], c["line"]
    if type(key[1]) is not int or key not in anchors:
        raise ValueError("Not an added line")
    if c.get("severity") not in ("high", "medium"):
        raise ValueError("severity")
    found = dict(path=key[0], line=key[1], severity=c["severity"])
    found.update({k: words(c[k], 400) for k in FIELDS})
    found["evidence"] = valid(evidence, c.get("evidence"))
    for name in ("start_line", "suggestion"):
        if name in c:
            found[name] = c[name]
    return found


def read_paths(tools, record):
    """Paths the tools actually read; replayed sessions fall back to recorded tool arguments."""
    if tools.log:
        return {str(p) for p in tools.reads}
    paths = set()
    for call in record.get("tool_calls") or ():
        args = call.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                continue
        if isinstance(args, dict) and isinstance(args.get("path"), str):
            paths.add(args["path"])
    return paths


def render(c, *, legacy=False):
    trigger, actual, expected = (c[k].rstrip(" .:") for k in ("trigger", "actual", "expected"))
    if legacy:
        return f"{trigger}: {actual} instead of {expected}. {c['impact']} Fix: {c['fix']}"[:1200]
    body = (f"**{c['root_cause'].rstrip('.')}**\n\n"
            f"{trigger}, {actual} instead of {expected}. {c['impact']}\n\n{c['fix']}")
    return body[:1200]


async def investigate(model, pr, data, anchors, make):
    sessions = []
    budget = policy()

    async def call(system, payload, tools, stage):
        record = await session.complete(model, system, payload, tools, budget.limits(stage), stage)
        sessions.append(record)
        return parse(record["output_text"])

    plan = check_plan(await call(PLAN, data, (), "plan"))
    rejected, reads, candidates, supported = [], set(), [], []
    report = dict(summary=summarize(plan["intent"]), comments=[], rejected=rejected)

    def reject(c, verdict, reason):
        c = c if isinstance(c, dict) else {}
        rejected.append(dict(path=c.get("path"), line=c.get("line"), verdict=verdict, reason=reason))

    async def investigate_group(risks):
        tools = make(budget.limits("investigate")["max_tool_calls"])
        found = await call(
            INVESTIGATE, dict(data, plan=dict(plan, risks=risks)), tools.tools(), "investigate"
        )
        return found, read_paths(tools, sessions[-1])

    groups = {}
    for risk in plan["risks"]:
        groups.setdefault(risk["focus"], []).append(risk)
    slots = min(Settings.load().specialists, len(groups))
    tasks = [[] for _ in range(slots)]
    for i, group in enumerate(groups.values()):
        tasks[i % slots].extend(group)
    report["investigated"] = []
    async with asyncio.TaskGroup() as pool:
        investigations = [pool.create_task(investigate_group(group)) for group in tasks]
    for task in investigations:
        found, group_reads = task.result()
        reads.update(group_reads)
        report["investigated"].extend(
            valid(
                lambda i: {"hypothesis": words(i["hypothesis"]), "outcome": words(i["outcome"])},
                rows(found, "investigated"),
            )
        )
        for raw in rows(found, "candidates"):
            try:
                c = candidate(raw, anchors)
            except (KeyError, TypeError, ValueError):
                reject(raw, "invalid", "Malformed or not on an added line.")
                continue
            c["evidence"] = [e for e in c["evidence"] if e["path"] in group_reads]
            if c["evidence"]:
                candidates.append(c)
            else:
                reject(c, "insufficient_evidence", "No evidence from files the tools read.")
    if candidates:
        tools = make(budget.limits("verify")["max_tool_calls"])
        payload = dict(data, plan=plan, candidates=candidates)
        payload.pop("base_context", None)
        anchors_to_check = {(c["path"], c["line"]) for c in candidates}
        payload["prior"] = [
            item for item in pr.get("prior", []) if (item.get("path"), item.get("line")) in anchors_to_check
        ]
        async with verification_tools(tools) as available:
            result = await call(VERIFY, payload, available, "verify")
        reads |= read_paths(tools, sessions[-1])
        verdicts = {}
        for v in rows(result, "verdicts"):
            if type(v.get("index")) is int and v.get("verdict") in VERDICTS:
                verdicts.setdefault(v["index"], v)
        for index, c in enumerate(candidates):
            v = verdicts.get(index, {"verdict": "insufficient_evidence"})
            reason = valid(lambda r: words(r, 300), [v.get("reason")]) or ["No verdict."]
            if v["verdict"] != "supported":
                reject(c, v["verdict"], reason[0])
                continue
            extra = [e for e in valid(evidence, v.get("evidence")) if e["path"] in reads]
            if "start_line" in v and "suggestion" not in c:
                c = dict(c, start_line=v["start_line"])
            supported.append(dict(c, evidence=c["evidence"] + extra))
    ranked = rank(supported, reject)
    report["detected"] = len(candidates)
    report["verified"] = len(supported)
    report["suppressed"] = []
    report["comments"] = publishable(
        [dict(c, body=render(c)) for c in ranked], pr, anchors, locations(ranked), report["suppressed"],
        legacy_render=lambda c: render(c, legacy=True),
    )
    report.setdefault("investigated", [])
    report["coverage"] = dict(
        mode="tools",
        tool_calls=sum(len(r.get("tool_calls") or ()) for r in sessions),
        files_read=len(reads),
    )
    return report
