import base64
import json
from fnmatch import fnmatchcase

from garmrr.settings import policy
from garmrr.contract import COMMANDS, TRUSTED

KEYS = {
    "rules",
    "exclude",
    "automatic",
    "path_rules",
    "guidance",
    "min_severity",
    "max_comments",
}
GUIDANCE = ["AGENTS.md", "CLAUDE.md"]


def settings(api, root, sha):
    response = api.get(root + "/contents/.garmrr.json", params={"ref": sha})
    if response.status_code == 404:
        response = api.get(root + "/contents/.bitreview.json", params={"ref": sha})
    if response.status_code == 404:
        return {}
    content = response.raise_for_status().json()
    if content["size"] > 12000:
        raise ValueError("Oversized policy")
    config = json.loads(base64.b64decode(content["content"]))
    if not isinstance(config, dict) or set(config) - KEYS:
        raise ValueError("Unknown policy")
    for name in ("rules", "exclude", "guidance"):
        if not strings(config.get(name, [])):
            raise ValueError(name)
    if len(config.get("guidance", [])) > 10:
        raise ValueError("guidance")
    scoped = config.get("path_rules", [])
    if not isinstance(scoped, list) or len(scoped) > 30 or not all(
        isinstance(r, dict)
        and set(r) == {"path", "rules"}
        and isinstance(r["path"], str)
        and strings(r["rules"])
        for r in scoped
    ):
        raise ValueError("path_rules")
    if type(config.get("automatic", True)) is not bool:
        raise ValueError("automatic")
    if config.get("min_severity", "medium") not in ("medium", "high"):
        raise ValueError("min_severity")
    # Old base-branch policies must continue to load without truncating reviews.
    config.pop("max_comments", None)
    return config


def strings(values):
    return isinstance(values, list) and all(isinstance(v, str) for v in values)


def batch_rules(config, batch):
    names = [file["filename"] for file in batch]
    return config.get("rules", []) + [
        rule
        for scoped in config.get("path_rules", [])
        if any(fnmatchcase(name, scoped["path"]) for name in names)
        for rule in scoped["rules"]
    ]


def commands(comments):
    """Latest review request id, full flag, pause state and help comment ids."""
    request, full, paused, helps = 0, False, False, []
    for c in sorted(comments, key=lambda c: c["id"]):
        words = (c.get("body") or "").split()
        if c.get("author_association") not in TRUSTED or (not words or words[0] not in COMMANDS):
            continue
        kind = " ".join(words[1:]) or "review"
        if kind in ("review", "full"):
            request, full = c["id"], kind == "full"
        elif kind in ("pause", "resume"):
            paused = kind == "pause"
        elif kind == "help":
            helps.append(c["id"])
    return request, full, paused, helps


def select(files, config):
    config_policy = policy()
    budget = config_policy.worker
    batches = []
    size = 0
    skipped = 0
    excluded = 0
    for file in files:
        if any(fnmatchcase(file["filename"], p) for p in config.get("exclude", [])):
            excluded += 1
            continue
        patch = file.get("patch")
        if not patch or (config_policy.request_chars and len(patch) > config_policy.request_chars):
            skipped += 1
            continue
        if not batches or (budget.patch_chars and size + len(patch) > budget.patch_chars):
            if len(batches) == budget.batches:
                skipped += 1
                continue
            batches.append([])
            size = 0
        batches[-1].append({"filename": file["filename"], "patch": patch})
        size += len(patch)
    return batches, skipped, excluded


def read(api, root, sha, path):
    from urllib.parse import quote

    if any(part in {"", ".", ".."} for part in path.split("/")):
        return None
    response = api.get(root + "/contents/" + quote(path, safe="/"), params={"ref": sha})
    if response.status_code == 404:
        return None
    item = response.raise_for_status().json()
    if item.get("type") != "file" or item.get("encoding") != "base64":
        return None
    return base64.b64decode(item["content"]).decode(errors="replace")


def guidance(api, root, sha, paths):
    found = {}
    budget = 8000
    for path in paths:
        text = read(api, root, sha, path) if budget > 0 else None
        if text:
            found[path] = text[:budget]
            budget -= len(found[path])
    return found


def base_context(api, root, sha, batch):
    import re

    context = {}
    for file in batch[:policy().worker.context_files]:
        path = file["filename"]
        match = re.search(r"^@@ -(\d+)", file["patch"], re.M)
        if not match or int(match[1]) == 0:
            continue
        text = read(api, root, sha, path)
        if text is None:
            continue
        lines = text.splitlines()
        start = max(0, int(match[1]) - 41)
        context[path] = {
            "start": start + 1,
            "text": "\n".join(lines[start : start + 100])[:4000],
        }
    return context
