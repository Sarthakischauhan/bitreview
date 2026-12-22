"""Standalone stdlib entry point copied to a Sprite. It clones the pinned commits, then serves file tools."""

import base64
import json
import os
import shutil
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path

HOME = Path(__file__).resolve().parent
ROOT = HOME / "review"
DEPTH = 50


def clone(url, base, head, exclude, paths):
    """Fetch exactly two commits. No hooks, filters, submodules or LFS downloads run."""
    repo, auth = HOME / "repo.git", HOME / "git-auth"
    env = dict(os.environ, GIT_DIR=str(repo), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(auth),
               GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1", LC_ALL="C")
    scheme = url.split(":", 1)[0]

    def git(*args, **extra):
        command = ["git", "-c", "protocol.allow=never", "-c", f"protocol.{scheme}.allow=always", *args]
        return subprocess.run(command, env=dict(env, **extra), check=True, stdout=subprocess.PIPE).stdout

    try:
        git("init", "-q", "--bare", "--template=")
        git("fetch", "-q", "--no-tags", f"--depth={DEPTH}", url, *dict.fromkeys((head, base)))
    finally:
        auth.unlink(missing_ok=True)
    for name, sha in (("head", head), ("base", base)):
        tree = ROOT / name
        tree.mkdir(parents=True)
        index = dict(GIT_INDEX_FILE=str(HOME / (name + ".index")), GIT_WORK_TREE=str(tree))
        git("read-tree", sha, **index)
        git("checkout-index", "-a", "-f", f"--prefix={tree}/", **index)
        for folder, _, files in os.walk(tree):
            for file in files:
                path = Path(folder, file)
                if any(fnmatchcase(path.relative_to(tree).as_posix(), p) for p in exclude):
                    path.unlink()
    (HOME / "history.json").write_text(json.dumps(history(git, repo, head, exclude, paths)))
    # Excluded files stay in the object store, so drop it once both trees exist.
    shutil.rmtree(repo)


def history(git, repo, head, exclude, paths):
    # The oldest fetched commits look as if they created every file.
    shallow = repo / "shallow"
    cut = set(shallow.read_text().split()) if shallow.exists() else set()
    entries = []
    for path in [p for p in paths if not any(fnmatchcase(p, e) for e in exclude)][:10]:
        log = git("log", "-6", "--format=%H%x00%cI%x00%B%x01", head, "--", ":(literal)" + path)
        for row in log.decode("utf-8", "replace").split("\x01"):
            sha, _, rest = row.strip().partition("\x00")
            date, _, message = rest.partition("\x00")
            if sha and sha not in cut:
                entries.append(dict(path=path, sha=sha, date=date, message=message[:500]))
    return entries


def main():
    encoded = (HOME / "request").read_text() if sys.argv[1] == "@request" else sys.argv[1]
    payload = json.loads(base64.b64decode(encoded))
    if payload["op"] == "clone":
        clone(**payload["args"])
        return
    sys.path.insert(0, str(HOME))
    from repository import RepoTools

    repo = RepoTools(ROOT / "head", ROOT / "base", history=HOME / "history.json",
                     output_bytes=payload["output_bytes"])
    methods = {fn.__name__: fn for fn in (
        repo.read_file, repo.read_base_version, repo.search_code, repo.find_references,
        repo.find_callers, repo.find_related_tests, repo.git_history,
    )}
    text = methods[payload["op"]](**payload["args"])
    print(json.dumps({"text": text, "reads": sorted(repo.reads)}))


if __name__ == "__main__":
    main()
