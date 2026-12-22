"""Read review policy, guidance and base excerpts from a pinned commit."""

import base64
import json
import re
from urllib.parse import quote

from garmrr.domain.policy import validate
from garmrr.settings import policy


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
