"""Worker-side snapshots of base and head for the agent's read-only repository tools."""

import json
import os
import re
import shutil
import tempfile
import time
from fnmatch import fnmatchcase
from pathlib import Path

from garmrr.adapters.sandbox.extract import MAX_BYTES, MAX_FILES, extract

KEEP = 30


def prepare(api, repo_root, full_name, base_sha, head_sha, changed_paths, exclude,
            root=Path(os.getenv("SNAPSHOT_ROOT", "/snapshots"))):
    """Download base and head once each; return snapshot ids relative to root, or None on any failure."""
    try:
        repo = full_name.replace("/", "__")
        if not re.fullmatch(r"[\w.-]+__[\w.-]+", repo) or ".." in repo:
            raise ValueError("repository name")
        if not all(re.fullmatch(r"[0-9a-f]{7,64}", s or "") for s in (base_sha, head_sha)):
            raise ValueError("commit sha")
        folder = Path(root) / repo
        folder.mkdir(parents=True, exist_ok=True)
        for sha in dict.fromkeys((base_sha, head_sha)):
            fetch(api, repo_root, sha, folder / sha, exclude)
        history(api, repo_root, head_sha, changed_paths, exclude, folder / f"{head_sha}.history.json")
        prune(folder, {base_sha, head_sha})
        return {
            "base": f"{repo}/{base_sha}",
            "head": f"{repo}/{head_sha}",
            "history": f"{repo}/{head_sha}.history.json",
        }
    except Exception as error:
        print(full_name, "snapshot failed", type(error).__name__, flush=True)
        return None


def fetch(api, repo_root, sha, target, exclude):
    if target.is_dir() and not target.is_symlink():
        os.utime(target)
        return
    work = Path(tempfile.mkdtemp(prefix=".tmp-", dir=target.parent))
    try:
        tree = work / "tree"
        tree.mkdir()
        with tempfile.TemporaryFile(dir=work) as raw:
            size = 0
            with api.stream("GET", f"{repo_root}/tarball/{sha}", follow_redirects=True) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("tarball too large")
                    raw.write(chunk)
            raw.seek(0)
            extract(raw, tree, exclude, MAX_FILES)
        tree.chmod(0o755)
        try:
            tree.rename(target)
        except OSError:
            if not target.is_dir():
                raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def history(api, repo_root, sha, changed_paths, exclude, target):
    if target.is_file():
        return
    entries = history_entries(api, repo_root, sha, changed_paths, exclude)
    if entries is None:
        return
    temp = target.with_name(f".tmp-{os.getpid()}-{target.name}")
    temp.write_text(json.dumps(entries))
    temp.replace(target)


def history_entries(api, repo_root, sha, changed_paths, exclude):
    entries = []
    try:
        paths = [p for p in changed_paths if not any(fnmatchcase(p, e) for e in exclude)]
        for path in list(dict.fromkeys(paths))[:10]:
            response = api.get(f"{repo_root}/commits", params=dict(sha=sha, path=path, per_page=5))
            for item in response.raise_for_status().json()[:5]:
                commit = item.get("commit") or {}
                entries.append(dict(
                    path=path,
                    sha=item.get("sha", ""),
                    date=((commit.get("committer") or commit.get("author") or {}).get("date") or ""),
                    message=(commit.get("message") or "")[:500],
                ))
    except Exception as error:
        print("history unavailable", type(error).__name__, flush=True)
        return
    return entries


def prune(folder, keep):
    now = time.time()
    snapshots = []
    for entry in folder.iterdir():
        if entry.name.startswith(".tmp-"):
            if now - entry.lstat().st_mtime > 3600:
                shutil.rmtree(entry, ignore_errors=True) if entry.is_dir() else entry.unlink(missing_ok=True)
        elif entry.is_dir() and not entry.is_symlink() and entry.name not in keep:
            snapshots.append(entry)
    snapshots.sort(key=lambda e: e.stat().st_mtime)
    for entry in snapshots[: max(0, len(snapshots) - (KEEP - len(keep)))]:
        shutil.rmtree(entry, ignore_errors=True)
        (folder / f"{entry.name}.history.json").unlink(missing_ok=True)


class PinnedStreams:
    """Keep GitHub authorization on the host and never persist the archives there."""

    def __init__(self, api, root, pr, paths):
        self.api, self.root = api, root
        self.refs = {key: pr[key]["sha"] for key in ("base", "head")}
        self.paths, self.exclude = paths, pr["exclude"]

    def archive(self, revision):
        sha = self.refs[revision]
        if not re.fullmatch("[0-9a-f]{40,64}", sha):
            raise ValueError("Invalid revision")
        with self.api.stream("GET", f"{self.root}/tarball/{sha}", follow_redirects=True) as response:
            response.raise_for_status()
            total = 0
            for chunk in response.iter_bytes(chunk_size=4 * 1024 * 1024):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise ValueError("Snapshot exceeds budget")
                yield chunk

    def history(self):
        return history_entries(self.api, self.root, self.refs["head"], self.paths, self.exclude)
