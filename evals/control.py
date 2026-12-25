import difflib
import json

from evals import ROOT, grade


def additions(case):
    for path, text in sorted(case["head"].items()):
        before = case["base"].get(path, "").splitlines()
        after = text.splitlines()
        for op, _, _, start, end in difflib.SequenceMatcher(None, before, after).get_opcodes():
            if op in ("insert", "replace"):
                for line in range(start + 1, end + 1):
                    yield {"path": path, "line": line, "body": "Please check this line."}


def measure(cases, limit):
    results = []
    for case in cases:
        result = {
            "id": case["id"],
            "defects": case["defects"],
            "findings": list(additions(case))[:limit],
        }
        result["grade"] = grade.grade(result)
        results.append(result)
    return grade.summarize(results)


def main():
    cases = [json.loads(p.read_text()) for p in sorted((ROOT / "evals/cases").glob("*.json"))]
    for split in ("dev", "heldout", "all"):
        selected = [c for c in cases if split in ("all", c.get("split", "dev"))]
        for limit in (1, None):
            metrics = measure(selected, limit)
            print(split, "first" if limit else "all", json.dumps(metrics, sort_keys=True))


if __name__ == "__main__":
    main()
