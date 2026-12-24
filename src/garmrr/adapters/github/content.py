"""Read review policy, guidance and base excerpts from a pinned commit."""

import base64
import json
import re
from urllib.parse import quote

import httpx

from garmrr.adapters.github.auth import pages
from garmrr.settings import policy

GUIDANCE = ["AGENTS.md", "CLAUDE.md"]
KEYS = {
    "rules",
    "exclude",
    "automatic",
    "path_rules",
    "guidance",
    "min_severity",
    "max_comments",
    "approve",
    "block",
    "labels",
}


def validate(config):
    """Check one repository's .garmrr.json."""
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
    for name in ("approve", "block"):
        if type(config.get(name, False)) is not bool:
            raise ValueError(name)
    if type(config.get("labels", False)) is not bool and not strings(config["labels"]):
        raise ValueError("labels")
    if config.get("min_severity", "medium") not in ("medium", "high"):
        raise ValueError("min_severity")
    # Old base-branch policies must continue to load without truncating reviews.
    config.pop("max_comments", None)
    return config


def strings(values):
    return isinstance(values, list) and all(isinstance(v, str) for v in values)


def load_config(api, root, sha):
    response = api.get(root + "/contents/.garmrr.json", params={"ref": sha})
    if response.status_code == 404:
        response = api.get(root + "/contents/.bitreview.json", params={"ref": sha})
    if response.status_code == 404:
        return {}
    content = response.raise_for_status().json()
    if content["size"] > 12000:
        raise ValueError("Oversized policy")
    config = json.loads(base64.b64decode(content["content"]))
    return validate(config)


def available_labels(api, root, allowed, current):
    """The repository's labels that garmrr may still add. allowed is true for any, or a list of names."""
    if not allowed:
        return []
    try:
        found = list(pages(api, root + "/labels"))
    except httpx.HTTPError as error:
        print(root, "labels unavailable", type(error).__name__, flush=True)
        return []
    skip = {label["name"] for label in current}
    return [dict(name=label["name"], description=(label.get("description") or "")[:200]) for label in found
            if label["name"] not in skip and (allowed is True or label["name"] in allowed)]


def read(api, root, sha, path):
    if any(part in {"", ".", ".."} for part in path.split("/")):
        return None
    response = api.get(root + "/contents/" + quote(path, safe="/"), params={"ref": sha})
    if response.status_code == 404:
        return None
    item = response.raise_for_status().json()
    if item.get("type") != "file" or item.get("encoding") != "base64":
        return None
    return base64.b64decode(item["content"]).decode(errors="replace")


def describe_renames(api, root, base, head, files):
    """Give pure renames a patch that says so, because GitHub sends none. The agent can then check what used the old path.

    An edited binary looks the same in GitHub's list, so the content must match the commit
    the pull request started from. The base branch may have moved on since.
    """
    moved = [f for f in files if f.get("status") == "renamed" and not f.get("changes") and not f.get("patch")]
    if not moved:
        return
    try:
        start = api.get(f"{root}/compare/{base}...{head}").raise_for_status().json()["merge_base_commit"]["sha"]
        tree = api.get(f"{root}/git/trees/{start}", params={"recursive": 1}).raise_for_status().json()["tree"]
    except httpx.HTTPError as error:
        print(root, "renames not checked", type(error).__name__, flush=True)
        return
    before = {item["path"]: item["sha"] for item in tree}
    for file in moved:
        if before.get(file["previous_filename"]) == file["sha"]:
            file["patch"] = f"renamed from {file['previous_filename']}, content unchanged"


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
