"""Standalone stdlib entry point copied to a fresh Sprite with no credentials."""

import base64
import json
import sys
from pathlib import Path

ROOT = Path("/tmp/review")


def main():
    sys.path.insert(0, str(Path(__file__).parent))
    from repository import RepoTools
    from extract import extract

    payload = json.loads(base64.b64decode(sys.argv[1]))
    if payload["op"] == "prepare":
        ROOT.mkdir()
        for revision in ("head", "base"):
            target = ROOT / revision
            target.mkdir()
            source = Path("/tmp") / (revision + ".tar.gz")
            with source.open("rb") as raw:
                extract(raw, target, payload["exclude"])
            source.unlink()
        return
    repo = RepoTools(ROOT / "head", ROOT / "base", history="/tmp/history.json",
                     output_bytes=payload["output_bytes"])
    methods = {fn.__name__: fn for fn in (
        repo.read_file, repo.read_base_version, repo.search_code, repo.find_references,
        repo.find_callers, repo.find_related_tests, repo.git_history,
    )}
    text = methods[payload["op"]](**payload["args"])
    print(json.dumps({"text": text, "reads": sorted(repo.reads)}))


if __name__ == "__main__":
    main()
