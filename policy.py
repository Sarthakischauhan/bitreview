import base64
import json
from fnmatch import fnmatchcase


def settings(api, root, sha):
    response = api.get(root + "/contents/.bitreview.json", params={"ref": sha})
    if response.status_code == 404:
        return {}
    content = response.raise_for_status().json()
    if content["size"] > 12000:
        raise ValueError("Oversized policy")
    config = json.loads(base64.b64decode(content["content"]))
    if not isinstance(config, dict) or set(config) - {"rules", "exclude", "automatic"}:
        raise ValueError("Unknown policy")
    for name in ("rules", "exclude"):
        values = config.get(name, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError(name)
    if type(config.get("automatic", True)) is not bool:
        raise ValueError("automatic")
    return config


def command(comments):
    return max(
        (
            c["id"]
            for c in comments
            if c.get("author_association") in {"OWNER", "MEMBER", "COLLABORATOR"}
            and (c.get("body") or "").strip() == "/bitreview"
        ),
        default=0,
    )


def select(files, config):
    batches = []
    size = 0
    skipped = 0
    excluded = 0
    for file in files:
        if any(fnmatchcase(file["filename"], p) for p in config.get("exclude", [])):
            excluded += 1
            continue
        patch = file.get("patch")
        if not patch or len(patch) > 42000:
            skipped += 1
            continue
        if not batches or size + len(patch) > 42000:
            if len(batches) == 4:
                skipped += 1
                continue
            batches.append([])
            size = 0
        batches[-1].append({"filename": file["filename"], "patch": patch})
        size += len(patch)
    return batches, skipped, excluded


def base_context(api, root, sha, batch):
    import re
    from urllib.parse import quote

    context = {}
    for file in batch[:5]:
        path = file["filename"]
        if any(part in {"", ".", ".."} for part in path.split("/")):
            continue
        match = re.search(r"^@@ -(\d+)", file["patch"], re.M)
        if not match or int(match[1]) == 0:
            continue
        response = api.get(
            root + "/contents/" + quote(path, safe="/"), params={"ref": sha}
        )
        if response.status_code == 404:
            continue
        item = response.raise_for_status().json()
        if item.get("type") != "file" or item.get("encoding") != "base64":
            continue
        lines = base64.b64decode(item["content"]).decode(errors="replace").splitlines()
        start = max(0, int(match[1]) - 41)
        context[path] = {
            "start": start + 1,
            "text": "\n".join(lines[start : start + 100])[:4000],
        }
    return context
