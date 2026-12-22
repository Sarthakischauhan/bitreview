"""Read-only repository tools over pinned base and head snapshots. No network, no credentials."""

import json
import os
import re
import shutil
import subprocess
import time
from fnmatch import fnmatchcase
from pathlib import Path


SNAPSHOT_ROOT = None
MAX_FILE = 1_000_000
MAX_FILES = 20_000
PER_CALL = 32_000
LINE = 300
SEARCH_SECONDS = 10
TESTS = ("test_*", "*_test.*", "*.test.*", "*.spec.*")
TEST_DIRS = {"tests", "test", "__tests__"}
DEFINES = r"(?:def|function|class|fn|func|fun|sub|struct|interface|trait|enum|type|const|let|var)"
ENCLOSING = re.compile(
    r"^\s*(?:(?:export|default|pub|public|private|protected|static|async|override)\s+)*"
    r"(?:def|function\*?|fn|func|fun|sub)\s+(?:\([^)]*\)\s*)?([A-Za-z_$][\w$]*)"
    r"|^\s*(?:(?:export|const|let|var)\s+)*([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>)"
)
TOP_LEVEL = re.compile(
    r"^(?:(?:export|default|pub|public|async)\s+)*"
    r"(?:def|class|function|fn|func|fun|struct|interface|trait|enum|type|const|let|var)\s+([A-Za-z_$][\w$]*)"
)
IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")


class ToolError(Exception):
    pass


def resolve(ref):
    """Map a snapshot id like "owner__repo/<sha>" to an existing directory or file under SNAPSHOT_ROOT."""
    if not isinstance(ref, str) or not ref or ref.startswith("/") or "\\" in ref or "\0" in ref:
        return None
    parts = ref.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    path = Path(SNAPSHOT_ROOT or os.getenv("SNAPSHOT_ROOT", "/snapshots"))
    for part in parts:
        path = path / part
        if path.is_symlink():
            return None
    return path if path.is_dir() or path.is_file() else None


def snapshot_from_files(root, name, files):
    """Write a snapshot directory root/name from {relative path: text}, for fixtures and tests."""
    folder = Path(root) / name
    for rel, text in files.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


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
        self.log = []
        self.reads = set()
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

    def run(self, name, args, fn):
        args = {k: v for k, v in args.items() if v is not None}
        paths = []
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
                text = fn(paths)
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
        self.log.append({"tool": name, "args": args, "paths": sorted(set(paths)), "bytes": len(text.encode())})
        return text

    # search engine: ripgrep with a Python fallback, both filtered through the same boundaries

    def scan(self, revision, pattern, limit, regex=False, word=False, accept=None, glob=None):
        allowed = set(self.files(revision))
        if glob:
            allowed = {rel for rel in allowed if fnmatchcase(rel, glob)}
        hits = []
        for rel, line_no, text in self.matches(revision, pattern, regex, word, allowed):
            if accept is None or accept(text):
                hits.append((rel, line_no, text))
                if len(hits) >= limit:
                    return hits, True
        return hits, False

    def matches(self, revision, pattern, regex, word, allowed):
        if shutil.which("rg"):
            yield from self.ripgrep(revision, pattern, regex, word, allowed)
            return
        if regex:
            try:
                test = re.compile(pattern).search
            except re.error as error:
                raise ToolError(f"invalid regex: {error}") from None
        elif word:
            test = re.compile(r"(?<![\w$])" + re.escape(pattern) + r"(?![\w$])").search
        else:
            test = lambda line: pattern in line  # noqa: E731
        deadline = time.monotonic() + SEARCH_SECONDS
        for rel in sorted(allowed):
            if time.monotonic() > deadline:
                raise ToolError("search timed out; narrow the pattern or path_glob")
            for i, line in enumerate(self.lines(revision, rel) or (), 1):
                if test(line):
                    yield rel, i, line

    def ripgrep(self, revision, pattern, regex, word, allowed):
        command = ["rg", "--json", "--no-config", "--no-messages", "--no-ignore", "--hidden", "--no-follow",
                   "--max-filesize", str(MAX_FILE), "--max-count", "200", "--sort", "path"]
        command += (["-w"] if word else []) + ([] if regex else ["-F"]) + ["-e", pattern]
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
        return self.run("read_file", dict(path=path, start_line=start_line, end_line=end_line, revision=revision),
                        lambda paths: self.excerpt(paths, path, start_line, end_line, revision))

    def excerpt(self, paths, path, start_line, end_line, revision):
        rel, _ = self.locate(revision, path)
        paths.append(rel)
        lines = self.lines(revision, rel)
        if lines is None:
            raise ToolError(f"{rel} is binary or larger than 1 MB")
        start = max(1, number(start_line, 1))
        end = min(number(end_line, start + 199), start + 399, len(lines))
        if start > len(lines):
            return f"{rel}@{revision} has {len(lines)} lines; start_line {start} is past the end"
        if end < start:
            raise ToolError("end_line must not be before start_line")
        self.reads.add(rel)
        body = [f"{rel}@{revision}:{n}: {clip(lines[n - 1])}" for n in range(start, end + 1)]
        if end < len(lines):
            body.append(f"[{rel}@{revision} has {len(lines)} lines; continue with start_line={end + 1}]")
        return "\n".join(body)

    def read_base_version(self, path, start_line=1, end_line=None):
        def go(paths):
            rel = clean(path)
            self.root("base")
            try:
                self.locate("base", rel)
            except ToolError:
                try:
                    self.locate("head", rel)
                except ToolError:
                    raise ToolError(f"{rel} not found at base or head") from None
                paths.append(rel)
                return f"{rel} is new in head; it has no base version"
            return self.excerpt(paths, rel, start_line, end_line, "base")

        return self.run("read_base_version", dict(path=path, start_line=start_line, end_line=end_line), go)

    def search_code(self, pattern, path_glob=None, revision="head", regex=False):
        def go(paths):
            if not isinstance(pattern, str) or not pattern or len(pattern) > 200:
                raise ToolError("pattern must be 1 to 200 characters")
            hits, more = self.scan(revision, pattern, 50, regex=bool(regex), glob=path_glob or None)
            if not hits:
                return f"no matches for {pattern!r} at {revision}"
            out, last = [], None
            for rel in dict.fromkeys(rel for rel, _, _ in hits):
                paths.append(rel)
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

        return self.run("search_code", dict(pattern=pattern, path_glob=path_glob, revision=revision, regex=regex), go)

    def find_references(self, symbol, revision="head"):
        def go(paths):
            name = identifier(symbol)
            hits, more = self.scan(revision, name, 60, word=True, accept=word_match(name))
            paths.extend(rel for rel, _, _ in hits)
            if not hits:
                return f"no references to {name} at {revision}"
            out = [f"{rel}@{revision}:{n}: {clip(text.strip())}" for rel, n, text in hits]
            if more:
                out.append("[60 references shown; use search_code with path_glob to narrow]")
            return "\n".join(out)

        return self.run("find_references", dict(symbol=symbol, revision=revision), go)

    def find_callers(self, symbol, revision="head"):
        def go(paths):
            name = identifier(symbol)
            call = re.compile(r"(?<![\w$])" + re.escape(name) + r"\s*\(")
            define = re.compile(
                r"\b" + DEFINES + r"\s+(?:\*\s*)?" + re.escape(name) + r"(?![\w$])"
                r"|\bfunc\s*\([^)]*\)\s*" + re.escape(name) + r"\s*\("
                r"|^\s*(?:(?:async|static|public|private|protected|override)\s+)*" + re.escape(name)
                + r"\s*\([^)]*\)\s*(?::[^{=]*)?\{\s*$"
            )
            hits, more = self.scan(revision, name, 40, word=True,
                                   accept=lambda text: bool(call.search(text)) and not define.search(text))
            if not hits:
                return f"no call sites of {name} at {revision} (definitions excluded)"
            out = []
            for rel, n, text in hits:
                paths.append(rel)
                out.append(f"{rel}@{revision}:{n} in {enclosing(self.lines(revision, rel) or [], n)}: {clip(text.strip())}")
            if more:
                out.append("[40 call sites shown]")
            return "\n".join(out)

        return self.run("find_callers", dict(symbol=symbol, revision=revision), go)

    def git_history(self, path):
        def go(paths):
            rel = clean(path)
            if not self.visible(rel):
                raise ToolError(f"{rel} not found")
            try:
                entries = json.loads(self.history.read_text()) if self.history else None
            except (OSError, ValueError):
                entries = None
            if not isinstance(entries, list):
                return "history unavailable"
            paths.append(rel)
            rows = [e for e in entries if isinstance(e, dict) and e.get("path") == rel][:10]
            if not rows:
                return f"no recorded commits for {rel} (history covers only changed files)"
            return "\n".join(
                f"{str(e.get('sha', ''))[:10]} {str(e.get('date', ''))[:10]} "
                + clip(" ".join(str(e.get("message", "")).split("\n", 1)[0].split()))
                for e in rows
            )

        return self.run("git_history", dict(path=path), go)

    def find_related_tests(self, path):
        def go(paths):
            rel = clean(path)
            revision = "head"
            try:
                self.locate("head", rel)
            except ToolError:
                if self.roots["base"] is None:
                    raise
                self.locate("base", rel)
                revision = "base"
            stem = rel.rsplit("/", 1)[-1].split(".", 1)[0]
            if stem in ("index", "__init__", "mod", "main", "lib"):
                stem = rel.rsplit("/", 2)[-2] if "/" in rel else stem
            symbols = [
                m[1] for line in self.lines(revision, rel) or [] if (m := TOP_LEVEL.match(line))
                and not m[1].startswith("_") and len(m[1]) > 2
            ][:20]
            terms = list(dict.fromkeys(t for t in [stem, *symbols] if IDENTIFIER.fullmatch(t)))
            if not terms:
                return f"no identifiers to search for in {rel}"
            module = re.compile(r"(?<![\w$])" + re.escape(stem) + r"(?![\w$])")
            names = "|".join(map(re.escape, terms[1:] or ["(?!)"]))
            used = re.compile(r"(?<![\w$.])(?:" + names + r")\s*\(|\b(?:import|from|require|use|include)\b.*(?<![\w$])(?:"
                              + names + r")(?![\w$])")
            found = []
            for test in self.files(revision):
                if test == rel or not is_test(test):
                    continue
                for n, line in enumerate(self.lines(revision, test) or (), 1):
                    if (direct := bool(module.search(line))) or used.search(line):
                        found.append((not direct and stem.lower() not in test.lower(), test, n, line))
                        break
            if not found:
                return f"no related tests found for {rel} (searched for {', '.join(terms[:8])})"
            found.sort()
            out = []
            for _, test, n, line in found[:15]:
                paths.append(test)
                out.append(f"{test}@{revision}:{n}: {clip(line.strip())}")
            return "\n".join(out)

        return self.run("find_related_tests", dict(path=path), go)

    def tools(self, wrap=None):
        from core_harness import Tool

        line = lambda text: {"type": "integer", "minimum": 1, "description": text}  # noqa: E731
        path = string("Repository-relative file path, for example src/app.py.")
        symbol = string("An identifier such as parse_config or UserService. No dots or parentheses.")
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
            (self.find_references, "Find whole-word uses of an identifier (definitions, imports, calls, mentions). "
             "Up to 60 lines.", {"symbol": symbol, "revision": REVISION}, ["symbol"]),
            (self.find_callers, "Find call sites of a function or method, excluding its definitions, each with the "
             "enclosing function name. Use it after a changed signature or return value to check unchanged callers. "
             "Up to 40 calls.", {"symbol": symbol, "revision": REVISION}, ["symbol"]),
            (self.read_base_version, "Read a file as it was before the PR, to compare old and new behavior. Says when "
             "the file is new in head.", {"path": path, "start_line": line("First line, default 1."),
                                          "end_line": line("Last line, default start_line + 199.")}, ["path"]),
            (self.git_history, "Recent commits that touched a changed file: sha, date and subject, up to 10.",
             {"path": path}, ["path"]),
            (self.find_related_tests, "Find test files that mention a file's module name or its top-level symbols. "
             "Up to 15 paths with the first matching line.", {"path": path}, ["path"]),
        ]
        return [
            Tool(wrap(fn.__name__) if wrap else fn, name=fn.__name__, description=text,
                 parameters={"type": "object", "properties": props, "required": required})
            for fn, text, props, required in specs
        ]


def identifier(symbol):
    if not isinstance(symbol, str) or not IDENTIFIER.fullmatch(symbol) or len(symbol) > 100:
        raise ToolError("symbol must be a single identifier such as parse_config")
    return symbol


def word_match(name):
    return re.compile(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])").search


def enclosing(lines, line_no):
    if not 0 < line_no <= len(lines):
        return "<module>"
    text = lines[line_no - 1]
    indent = len(text) - len(text.lstrip())
    for i in range(line_no - 1, -1, -1):
        row = lines[i]
        if not row.strip():
            continue
        level = len(row) - len(row.lstrip())
        if (m := ENCLOSING.match(row)) and (level < indent or i == line_no - 1):
            return (m[1] or m[2]) + "()"
    return "<module>"
