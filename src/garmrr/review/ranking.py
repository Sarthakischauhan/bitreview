"""Evidence ranking within a batch and one publication policy across all batches."""

import re


def rank(supported, reject):
    best = {}
    for item in supported:
        root = " ".join(re.findall(r"\w+", item["root_cause"].casefold()))
        evidence = {(e["revision"], e["path"], e["line"]): e for e in item["evidence"]}
        item["evidence"] = list(evidence.values())
        previous = best.get(root)
        if previous is None:
            best[root] = item
            continue
        if priority(item) < priority(previous):
            best[root], item = item, previous
        reject(item, "duplicate", "Same root cause as another finding.")
    return sorted(best.values(), key=priority)


def priority(item):
    return item["severity"] != "high", -len(item["evidence"])


def select_comments(comments, limit, suppressed):
    ordered = sorted(comments, key=lambda c: not c["body"].startswith("**High**"))
    for c in ordered[limit:]:
        suppressed.append(dict(path=c["path"], line=c["line"], reason="max_comments"))
    return ordered[:limit]
