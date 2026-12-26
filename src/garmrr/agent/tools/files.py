"""Read-only tools over pinned base and head snapshots, for a review without a sandbox. With one the agent has a shell."""

import json
import os
import re
import shutil
import subprocess
import time
from fnmatch import fnmatchcase
from pathlib import Path

from core_harness import Tool

MAX_FILE = 1_000_000
MAX_FILES = 20_000
PER_CALL = 32_000
LINE = 300
SEARCH_SECONDS = 10
TESTS = ("test_*", "*_test.*", "*.test.*", "*.spec.*")
TEST_DIRS = {"tests", "test", "__tests__"}

class ToolError(Exception):
    pass


def resolve(ref):
    """Map a snapshot id like "owner__repo/<sha>" to an existing directory or file under SNAPSHOT_ROOT."""
    if not isinstance(ref, str) or not ref or ref.startswith("/") or "\\" in ref or "\0" in ref:
        return None
    parts = ref.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    path = Path(os.getenv("SNAPSHOT_ROOT", "/snapshots"))
    for part in parts:
        path = path / part
        if path.is_symlink():
            return None
    return path if path.is_dir() or path.is_file() else None


def clean(path):
    if not isinstance(path, str) or not path.strip() or len(path) > 1000:
        raise ToolError("path must be a repository-relative file path")
    if path.startswith("/") or "\\" in path or "\0" in path or re.match(r"^[A-Za-z]:", path):
        raise ToolError("absolute paths are not allowed; use a repository-relative path")
    parts = [p for p in path.strip().split("/") if p not in ("", ".")]
    if ".." in parts or not parts:
        raise ToolError("path must stay inside the repository")
    return "/".join(parts)


def clip(line):
    return line if len(line) <= LINE else line[:LINE] + " …"


def number(value, default):
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ToolError("line numbers must be integers") from None


def is_test(rel):
    parts = rel.split("/")
    return any(fnmatchcase(parts[-1], p) for p in TESTS) or bool(TEST_DIRS & set(parts[:-1]))


def string(text):
    return {"type": "string", "description": text}


REVISION = {"type": "string", "enum": ["head", "base"], "description": "head (the PR) or base (before the PR). Default head."}


class RepoTools:
    def __init__(self, head, base=None, exclude=(), max_calls=None, max_bytes=None, history=None, output_bytes=PER_CALL):
        self.output_bytes = output_bytes
        self.roots = {"head": Path(head), "base": Path(base) if base else None}
        self.exclude = list(exclude)
        self.max_calls, self.max_bytes = max_calls, max_bytes
        self.history = Path(history) if history else None
        self.calls = self.used = 0
        self._files = {}

    # boundaries

    def visible(self, rel):
        return not any(fnmatchcase(rel, p) for p in self.exclude)

    def root(self, revision):
        if revision not in ("head", "base"):
            raise ToolError('revision must be "head" or "base"')
        if self.roots[revision] is None:
            raise ToolError("base snapshot unavailable; only head can be read")
        return self.roots[revision]

    def locate(self, revision, path):
        rel = clean(path)
        target = self.root(revision)
        if not self.visible(rel):
            raise ToolError(f"{rel} not found at {revision}")
        for part in rel.split("/"):
            target = target / part
            if target.is_symlink():
                raise ToolError(f"{rel} is behind a symlink and cannot be read")
        if not target.is_file():
            raise ToolError(f"{rel} not found at {revision}")
        return rel, target

    def lines(self, revision, rel):
        """Text lines of a visible file, or None for binary, oversized or unreadable files."""
        target = self.root(revision) / rel
        try:
            if target.stat().st_size > MAX_FILE:
                return None
            data = target.read_bytes()
        except OSError:
            return None
        if b"\0" in data[:4096]:
            return None
        return data.decode("utf-8", "replace").splitlines()

    def text(self, path, revision):
        """The lines of a visible file, for checking a quote. Spends none of the agent's budget."""
        try:
            return self.lines(revision, self.locate(revision, path)[0]) or []
        except ToolError:
            return []

    def files(self, revision):
        if revision not in self._files:
            root, found = self.root(revision), []
            for folder, dirs, names in os.walk(root):
                dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(folder, d)))
                for name in sorted(names):
                    full = os.path.join(folder, name)
                    rel = Path(full).relative_to(root).as_posix()
                    if os.path.islink(full) or not self.visible(rel) or os.path.getsize(full) > MAX_FILE:
                        continue
                    found.append(rel)
                if len(found) >= MAX_FILES:
                    break
            self._files[revision] = found[:MAX_FILES]
        return self._files[revision]

    # accounting

    def run(self, name, fn):
        if (self.max_calls is not None and self.calls >= self.max_calls) or (
            self.max_bytes is not None and self.used >= self.max_bytes
        ):
            text = (
                f"budget exhausted: {self.calls} tool calls and {self.used} bytes used. "
                "Do not call more tools; finish the review with the evidence you have."
            )
        else:
            self.calls += 1
            try:
                text = fn()
            except ToolError as error:
                text = f"error: {error}"
            except Exception as error:
                text = f"error: {name} failed ({type(error).__name__})"
            room = self.output_bytes
            if self.max_bytes is not None:
                left = self.max_bytes - self.used
                room = left if room is None else min(room, left)
            data = text.encode()
            if room is not None and len(data) > room:
                note = "\n[output truncated by the byte budget]"
                keep = max(0, room - len(note))
                text = (data[:keep].decode("utf-8", "ignore") + note).encode()[:room].decode("utf-8", "ignore")
            self.used += len(text.encode())
        return text

    # search engine: ripgrep with a Python fallback, both filtered through the same boundaries

    def scan(self, revision, pattern, limit, regex=False, glob=None):
        allowed = set(self.files(revision))
        if glob:
            allowed = {rel for rel in allowed if fnmatchcase(rel, glob)}
        hits = []
        for hit in self.matches(revision, pattern, regex, allowed):
            hits.append(hit)
            if len(hits) >= limit:
                return hits, True
        return hits, False

    def matches(self, revision, pattern, regex, allowed):
        if shutil.which("rg"):
            yield from self.ripgrep(revision, pattern, regex, allowed)
            return
        if regex:
            try:
                test = re.compile(pattern).search
            except re.error as error:
                raise ToolError(f"invalid regex: {error}") from None
        else:
            test = lambda line: pattern in line  # noqa: E731
        deadline = time.monotonic() + SEARCH_SECONDS
        for rel in sorted(allowed):
            if time.monotonic() > deadline:
                raise ToolError("search timed out; narrow the pattern or path_glob")
            for i, line in enumerate(self.lines(revision, rel) or (), 1):
                if test(line):
                    yield rel, i, line

    def ripgrep(self, revision, pattern, regex, allowed):
        command = ["rg", "--json", "--no-config", "--no-messages", "--no-ignore", "--hidden", "--no-follow",
                   "--max-filesize", str(MAX_FILE), "--max-count", "200", "--sort", "path"]
        command += ([] if regex else ["-F"]) + ["-e", pattern]
        deadline = time.monotonic() + SEARCH_SECONDS
        proc = subprocess.Popen(command, cwd=self.root(revision), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
        binary = {}
        try:
            for raw in proc.stdout:
                if time.monotonic() > deadline:
                    raise ToolError("search timed out; narrow the pattern or path_glob")
                event = json.loads(raw)
                if event.get("type") != "match":
                    continue
                data = event["data"]
                rel = data["path"].get("text", "").removeprefix("./")
                if rel not in allowed:
                    continue
                if rel not in binary:
                    binary[rel] = self.lines(revision, rel) is None
                if not binary[rel]:
                    yield rel, data["line_number"], data["lines"].get("text", "").rstrip("\r\n")
            proc.wait(timeout=SEARCH_SECONDS)
            if proc.returncode == 2 and "regex" in (message := proc.stderr.read()):
                reason = [line.strip() for line in message.splitlines() if line.strip().startswith("error")]
                raise ToolError(f"invalid pattern: {(reason or ['regex parse error'])[-1][:200]}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()

    # tools

    def read_file(self, path, start_line=1, end_line=None, revision="head"):
        return self.run("read_file", lambda: self.excerpt(path, start_line, end_line, revision))

    def excerpt(self, path, start_line, end_line, revision):
        rel, _ = self.locate(revision, path)
        lines = self.lines(revision, rel)
        if lines is None:
            raise ToolError(f"{rel} is binary or larger than 1 MB")
        start = max(1, number(start_line, 1))
        end = min(number(end_line, start + 199), start + 399, len(lines))
        if start > len(lines):
            return f"{rel}@{revision} has {len(lines)} lines; start_line {start} is past the end"
        if end < start:
            raise ToolError("end_line must not be before start_line")
        body = [f"{rel}@{revision}:{n}: {clip(lines[n - 1])}" for n in range(start, end + 1)]
        if end < len(lines):
            body.append(f"[{rel}@{revision} has {len(lines)} lines; continue with start_line={end + 1}]")
        return "\n".join(body)

    def search_code(self, pattern, path_glob=None, revision="head", regex=False):
        def go():
            if not isinstance(pattern, str) or not pattern or len(pattern) > 200:
                raise ToolError("pattern must be 1 to 200 characters")
            hits, more = self.scan(revision, pattern, 50, regex=bool(regex), glob=path_glob or None)
            if not hits:
                return f"no matches for {pattern!r} at {revision}"
            out, last = [], None
            for rel in dict.fromkeys(rel for rel, _, _ in hits):
                lines = self.lines(revision, rel) or []
                wanted = {n for r, n, _ in hits if r == rel}
                shown = sorted({i for n in wanted for i in range(n - 2, n + 3) if 1 <= i <= len(lines)})
                for i in shown:
                    if last is not None and (last[0] != rel or i != last[1] + 1):
                        out.append("--")
                    mark = ":" if i in wanted else "-"
                    out.append(f"{rel}@{revision}:{i}{mark} {clip(lines[i - 1])}")
                    last = rel, i
            if more:
                out.append("[50 matches shown; narrow the pattern or path_glob for more]")
            return "\n".join(out)

        return self.run("search_code", go)

    def git_history(self, path):
        def go():
            rel = clean(path)
            if not self.visible(rel):
                raise ToolError(f"{rel} not found")
            try:
                entries = json.loads(self.history.read_text()) if self.history else None
            except (OSError, ValueError):
                entries = None
            if not isinstance(entries, list):
                return "history unavailable"
            rows = [e for e in entries if isinstance(e, dict) and e.get("path") == rel][:10]
            if not rows:
                return f"no recorded commits for {rel} (history covers only changed files)"
            return "\n".join(
                f"{str(e.get('sha', ''))[:10]} {str(e.get('date', ''))[:10]} "
                + clip(" ".join(str(e.get("message", "")).split("\n", 1)[0].split()))
                for e in rows
            )

        return self.run("git_history", go)

    def tools(self):
        line = lambda text: {"type": "integer", "minimum": 1, "description": text}  # noqa: E731
        path = string("Repository-relative file path, for example src/app.py.")
        specs = [
            (self.read_file, "Read lines of a file at head (the PR) or base. Returns up to 400 lines prefixed "
             "path@revision:LINE. Use it to check a hypothesis about code outside the patch.",
             {"path": path, "start_line": line("First line, default 1."),
              "end_line": line("Last line, default start_line + 199, at most start_line + 399."),
              "revision": REVISION}, ["path"]),
            (self.search_code, "Search the repository text. Fixed-string by default; set regex true for a regular "
             "expression. Returns up to 50 matches with 2 lines of context, prefixed path@revision:LINE.",
             {"pattern": string("Text or regex to find, at most 200 characters."),
              "path_glob": string("Optional glob on the repository path, for example src/*.py. A star also matches slashes."),
              "revision": REVISION, "regex": {"type": "boolean", "description": "Treat pattern as a regex. Default false."}},
             ["pattern"]),
            (self.git_history, "Recent commits that touched a changed file: sha, date and subject, up to 10.",
             {"path": path}, ["path"]),
        ]
        return [
            Tool(fn, name=fn.__name__, description=text,
                 parameters={"type": "object", "properties": props, "required": required})
            for fn, text, props, required in specs
        ]
