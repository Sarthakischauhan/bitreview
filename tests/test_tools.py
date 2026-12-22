import asyncio
import io
import json
import os
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from garmrr.adapters.github import snapshot
from garmrr.repositories.reviews import Reviews
from garmrr.services import pull_request
from garmrr.agent.tools.files import RepoTools, resolve, snapshot_from_files

BASE = {
    "pricing.py": "def discount(total):\n    if total > 100:\n        return total * 0.1\n    return 0.0\n",
    "checkout.py": (
        "from pricing import discount\n\n\n"
        "def checkout(cart):\n"
        "    total = sum(cart)\n"
        "    return round(total - discount(total), 2)\n"
    ),
    "tests/test_checkout.py": "from checkout import checkout\n\n\ndef test_small():\n    assert checkout([5]) == 5\n",
    "secret/keys.py": "TOKEN = 'discount'\n",
    "README.md": "Pricing rules.\n",
}
HEAD = dict(
    BASE,
    **{
        "pricing.py": "def discount(total):\n    if total > 100:\n        return total * 0.1\n    return None\n",
        "coupons.py": "def apply(code):\n    return code.upper()\n",
        "logo.png": "\0PNG discount",
    },
)


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.head = snapshot_from_files(self.root, "o__r/head", HEAD)
        self.base = snapshot_from_files(self.root, "o__r/base", BASE)

    def tools(self, **kw):
        kw.setdefault("exclude", ["secret/*"])
        return RepoTools(self.head, self.base, **kw)

    def test_schemas(self):
        tools = self.tools().tools()
        names = [t.name for t in tools]
        self.assertEqual(names, ["read_file", "search_code", "find_references", "find_callers",
                                 "read_base_version", "git_history", "find_related_tests"])
        for tool in tools:
            schema = tool.get_schema()["parameters"]
            self.assertEqual(schema["type"], "object")
            self.assertTrue(set(schema["required"]) <= set(schema["properties"]))
        read = tools[0]
        text = asyncio.run(read.execute(sink=None, args={"path": "pricing.py", "extra": 1}))
        self.assertIn("pricing.py@head:4:     return None", text)

    def test_read_file(self):
        t = self.tools()
        self.assertEqual(t.read_file("pricing.py", 4, 4), "pricing.py@head:4:     return None")
        self.assertEqual(t.read_file("./pricing.py", 4, 4, "base"), "pricing.py@base:4:     return 0.0")
        long = snapshot_from_files(self.root, "o__r/long", {"a.py": "x\n" * 900})
        text = RepoTools(long).read_file("a.py", 1, 900)
        self.assertEqual(len(text.splitlines()), 401)
        self.assertIn("continue with start_line=401", text)
        self.assertIn("past the end", t.read_file("pricing.py", 50))
        self.assertIn("not found", t.read_file("nope.py"))
        self.assertEqual(t.reads, {"pricing.py"})
        self.assertEqual(t.log[0], {"tool": "read_file", "args": {"path": "pricing.py", "start_line": 4,
                                    "end_line": 4, "revision": "head"}, "paths": ["pricing.py"],
                                    "bytes": len("pricing.py@head:4:     return None")})
        self.assertIn("unavailable", RepoTools(self.head).read_file("pricing.py", revision="base"))
        self.assertIn("revision", t.read_file("pricing.py", revision="main"))

    def test_read_base_version(self):
        t = self.tools()
        self.assertIn("pricing.py@base:4:     return 0.0", t.read_base_version("pricing.py"))
        self.assertEqual(t.read_base_version("coupons.py"), "coupons.py is new in head; it has no base version")
        self.assertIn("not found", t.read_base_version("missing.py"))

    def test_search_code(self):
        for rg in ("/usr/bin/rg", None):
            with self.subTest(rg=rg), patch("garmrr.agent.tools.files.shutil.which", return_value=rg):
                t = self.tools()
                text = t.search_code("discount(")
                self.assertIn("checkout.py@head:6: ", text)
                self.assertIn("checkout.py@head:4- def checkout(cart):", text)
                self.assertIn("pricing.py@head:1: def discount(total):", text)
                self.assertNotIn("secret", text)
                self.assertNotIn("logo.png", text)
                self.assertIn("no matches", t.search_code("discount(", path_glob="tests/*"))
                regex = t.search_code(r"return (None|0\.0)", regex=True, revision="base")
                self.assertIn("pricing.py@base:4: ", regex)
                self.assertIn("error", t.search_code("(", regex=True))
                self.assertEqual(t.log[0]["paths"], ["checkout.py", "pricing.py"])

    def test_exclusion_and_boundaries(self):
        t = self.tools()
        for path in ("secret/keys.py", "/etc/passwd", "../base/pricing.py", "a/../../x", ""):
            self.assertTrue(t.read_file(path).startswith("error:"), path)
        self.assertIn("not found", t.read_file("secret/keys.py"))
        self.assertNotIn("secret", t.find_references("TOKEN"))
        self.assertIn("not found", t.git_history("secret/keys.py"))
        os.symlink(self.base / "pricing.py", self.head / "link.py")
        os.symlink(self.base, self.head / "linked")
        self.assertIn("symlink", t.read_file("link.py"))
        self.assertIn("symlink", t.read_file("linked/pricing.py"))
        self.assertNotIn("link", RepoTools(self.head).search_code("def discount"))
        self.assertIn("binary", t.read_file("logo.png"))
        big = snapshot_from_files(self.root, "o__r/big", {"big.py": "x = 1\n" * 200_000})
        self.assertIn("1 MB", RepoTools(big).read_file("big.py"))
        self.assertIn("no matches", RepoTools(big).search_code("x = 1"))

    def test_budget(self):
        t = self.tools(max_calls=2)
        t.read_file("pricing.py")
        t.read_file("nope.py")
        self.assertIn("budget exhausted", t.search_code("discount"))
        self.assertEqual(len(t.log), 3)
        t = self.tools(max_bytes=60)
        self.assertIn("truncated", t.read_file("checkout.py"))
        self.assertIn("budget exhausted", t.read_file("pricing.py"))
        self.assertLessEqual(t.used, 60)

    def test_references_and_callers(self):
        t = self.tools()
        refs = t.find_references("discount")
        self.assertIn("checkout.py@head:1: from pricing import discount", refs)
        self.assertIn("pricing.py@head:1: def discount(total):", refs)
        self.assertIn("identifier", t.find_references("a.b"))
        callers = t.find_callers("discount")
        self.assertEqual(callers, "checkout.py@head:6 in checkout(): return round(total - discount(total), 2)")
        code = {
            "lib.js": "export function load(x) {\n  return x\n}\nconst run = async () => {\n  await load(1)\n}\nload(2)\n",
            "svc.py": "class Svc:\n    def load(self):\n        pass\n\n    def go(self):\n        self.load()\n",
            "main.go": "func (s *S) load() int {\n  return 1\n}\nfunc start() {\n  s.load()\n}\n",
        }
        mixed = RepoTools(snapshot_from_files(self.root, "o__r/mixed", code)).find_callers("load")
        self.assertEqual(mixed.splitlines(), [
            "lib.js@head:5 in run(): await load(1)",
            "lib.js@head:7 in <module>: load(2)",
            "main.go@head:5 in start(): s.load()",
            "svc.py@head:6 in go(): self.load()",
        ])

    def test_related_tests(self):
        t = self.tools()
        self.assertEqual(t.find_related_tests("checkout.py"),
                         "tests/test_checkout.py@head:1: from checkout import checkout")
        self.assertIn("no related tests", t.find_related_tests("coupons.py"))
        files = {
            "src/parser.py": "def parse(text):\n    return text\n",
            "src/__tests__/parser.test.js": "import { parse } from '../parser'\n",
            "tests/test_other.py": "from src.util import parse\n",
            "pkg/parser_test.go": "func TestParser(t *testing.T) {}\n",
            "docs/parser.md": "parse\n",
        }
        found = RepoTools(snapshot_from_files(self.root, "o__r/p", files)).find_related_tests("src/parser.py")
        self.assertEqual([line.split("@")[0] for line in found.splitlines()],
                         ["src/__tests__/parser.test.js", "tests/test_other.py"])

    def test_history(self):
        t = self.tools()
        self.assertEqual(t.git_history("pricing.py"), "history unavailable")
        path = self.root / "o__r/head.history.json"
        rows = [{"path": "pricing.py", "sha": f"{i:040x}", "date": "2026-12-01T00:00:00Z",
                 "message": f"fix: change {i}\n\nbody"} for i in range(12)]
        path.write_text(json.dumps(rows))
        text = self.tools(history=path).git_history("pricing.py")
        self.assertEqual(len(text.splitlines()), 10)
        self.assertEqual(text.splitlines()[0], "0000000000 2026-12-01 fix: change 0")
        self.assertIn("no recorded commits", self.tools(history=path).git_history("checkout.py"))

    def test_resolve(self):
        with patch("garmrr.agent.tools.files.SNAPSHOT_ROOT", str(self.root)):
            self.assertEqual(resolve("o__r/head"), self.head)
            os.symlink(self.head, self.root / "o__r/evil")
            (self.root / "o__r/head.history.json").write_text("[]")
            self.assertEqual(resolve("o__r/head.history.json"), self.root / "o__r/head.history.json")
            for bad in ("/etc", "o__r/../o__r/head", "o__r/missing", "o__r/evil", "", None, "o__r//head"):
                self.assertIsNone(resolve(bad), bad)

    def test_return_contract_fixture(self):
        """A changed return contract leads from the changed function to an unchanged caller and its test."""
        t = self.tools()
        self.assertIn("return None", t.read_file("pricing.py"))
        self.assertIn("return 0.0", t.read_base_version("pricing.py"))
        callers = t.find_callers("discount")
        caller = callers.split("@")[0]
        self.assertEqual(caller, "checkout.py")
        self.assertIn("in checkout()", callers)
        self.assertEqual(BASE[caller], HEAD[caller])
        self.assertIn("tests/test_checkout.py", t.find_related_tests(caller))
        self.assertIn("checkout([5])", t.read_file("tests/test_checkout.py"))
        self.assertEqual(t.reads, {"pricing.py", "tests/test_checkout.py"})
        self.assertEqual([e["tool"] for e in t.log], ["read_file", "read_base_version", "find_callers",
                                                      "find_related_tests", "read_file"])


def tarball(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        top = tarfile.TarInfo("o-r-abc")
        top.type = tarfile.DIRTYPE
        archive.addfile(top)
        for name, data in entries:
            info = tarfile.TarInfo(name)
            if isinstance(data, tuple):
                info.type, info.linkname = data
                archive.addfile(info)
            else:
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.seen = []

    def serve(self, req):
        self.seen.append(req.url.path)
        path = req.url.path
        if path.endswith("/tarball/" + "0" * 40):
            return httpx.Response(404)
        if path.endswith("/tarball/" + "a" * 40):
            return httpx.Response(302, headers={"Location": "https://codeload.example.org/o/r/" + "a" * 40})
        if "codeload" in str(req.url) or "/tarball/" in path:
            return httpx.Response(200, content=tarball([
                ("o-r-abc/src/app.py", b"print(1)\n"),
                ("o-r-abc/src/link.py", (tarfile.SYMTYPE, "/etc/passwd")),
                ("o-r-abc/src/hard.py", (tarfile.LNKTYPE, "o-r-abc/src/app.py")),
                ("o-r-abc/../escape.py", b"bad"),
                ("/abs.py", b"bad"),
                ("other/x.py", b"bad"),
                ("o-r-abc/secret/key.py", b"bad"),
                ("o-r-abc/big.bin", b"x" * 1_000_001),
            ]))
        if path.endswith("/commits"):
            name = req.url.params["path"]
            return httpx.Response(200, json=[{"sha": "f" * 40, "commit": {
                "message": f"fix: {name}", "committer": {"date": "2026-12-01T00:00:00Z"}}}])
        return httpx.Response(404)

    def prepare(self, base="a" * 40, head="b" * 40, changed=("src/app.py", "secret/key.py")):
        with httpx.Client(base_url="https://api.example.org", transport=httpx.MockTransport(self.serve)) as api:
            return snapshot.prepare(api, "/repos/o/r", "o/r", base, head, list(changed), ["secret/*"], self.root)

    def test_prepare(self):
        result = self.prepare()
        self.assertEqual(result, {"base": "o__r/" + "a" * 40, "head": "o__r/" + "b" * 40,
                                  "history": "o__r/" + "b" * 40 + ".history.json"})
        head = self.root / result["head"]
        files = sorted(p.relative_to(head).as_posix() for p in head.rglob("*") if not p.is_dir())
        self.assertEqual(files, ["src/app.py"])
        self.assertFalse((self.root / "escape.py").exists() or (self.root / "o__r/escape.py").exists())
        self.assertEqual(sorted(p.name for p in (self.root / "o__r").iterdir()),
                         sorted(["a" * 40, "b" * 40, "b" * 40 + ".history.json"]))
        history = json.loads((self.root / result["history"]).read_text())
        self.assertEqual(history, [{"path": "src/app.py", "sha": "f" * 40, "date": "2026-12-01T00:00:00Z",
                                    "message": "fix: src/app.py"}])
        calls = len(self.seen)
        self.assertEqual(self.prepare(), result)
        self.assertEqual(len(self.seen), calls)
        with patch("garmrr.agent.tools.files.SNAPSHOT_ROOT", str(self.root)):
            tools = RepoTools(resolve(result["head"]), resolve(result["base"]),
                              history=resolve(result["history"]))
            self.assertIn("src/app.py@base:1: print(1)", tools.read_base_version("src/app.py"))
            self.assertIn("fix: src/app.py", tools.git_history("src/app.py"))

    def test_failures(self):
        self.assertIsNone(self.prepare(head="c" * 40 + "/../x"))
        self.assertIsNone(self.prepare(base="0" * 40))
        with httpx.Client(base_url="https://api.example.org", transport=httpx.MockTransport(self.serve)) as api:
            self.assertIsNone(snapshot.prepare(api, "/repos/o/r", "../r", "a" * 40, "b" * 40, [], [], self.root))
        with patch("garmrr.adapters.github.snapshot.MAX_FILES", 0):
            self.assertIsNone(self.prepare(head="d" * 40))
        self.assertEqual(list((self.root / "o__r").glob(".tmp-*")), [])

    def test_prune(self):
        folder = self.root / "o__r"
        for i in range(33):
            (folder / f"{i:040x}").mkdir(parents=True)
            os.utime(folder / f"{i:040x}", (i, i))
        self.prepare()
        names = {p.name for p in folder.iterdir() if p.is_dir()}
        self.assertEqual(len(names), 30)
        self.assertTrue({"a" * 40, "b" * 40} <= names)
        self.assertNotIn(f"{0:040x}", names)


class WorkerTests(unittest.TestCase):
    def run_worker(self, flag):
        files = [{"filename": "a.py", "patch": "@@ -1 +1 @@\n-x\n+y"}]
        config = {"exclude": ["gen/*"]}
        pr = {"base": {"sha": "base"}, "title": "t", "draft": False, "state": "open", "head": {"sha": "abc"}}

        def handle(req):
            path = req.url.path
            if req.method == "POST":
                return httpx.Response(201, json={})
            if path.endswith(".garmrr.json"):
                import base64
                body = base64.b64encode(json.dumps(config).encode()).decode()
                return httpx.Response(200, json={"size": 10, "content": body})
            if "/contents/" in path:
                return httpx.Response(404)
            if path.endswith("/files"):
                return httpx.Response(200, json=files)
            if path.endswith(("/comments", "/reviews", "/reactions")):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=pr)

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table done(id text primary key)")
        snap = {"base": "o__r/base", "head": "o__r/abc", "history": "o__r/abc.history.json"}
        with (
            httpx.Client(base_url="https://e.org", transport=httpx.MockTransport(handle)) as api,
            patch.dict(os.environ, BOT_LOGIN="app[bot]", REPO_TOOLS=flag),
            patch("garmrr.services.pull_request.prepare", return_value=snap) as prepare,
            patch("garmrr.services.pull_request.review", return_value={"summary": "S", "comments": []}) as review,
        ):
            asyncio.run(pull_request.process(api, Reviews(db), "/repos/o/r/pulls/1", pr, True))
        return prepare, review.call_args.args[0]

    def test_flag(self):
        prepare, sent = self.run_worker("true")
        self.assertEqual(prepare.call_args.args[1:], ("/repos/o/r", "o/r", "base", "abc", ["a.py"], ["gen/*"]))
        self.assertEqual(sent["snapshot"]["head"], "o__r/abc")
        self.assertEqual(sent["exclude"], ["gen/*"])
        prepare, sent = self.run_worker("false")
        prepare.assert_not_called()
        self.assertNotIn("snapshot", sent)
        self.assertEqual(sent["exclude"], ["gen/*"])

    def test_payload(self):
        captured = {}

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json):
                captured.update(json)
                return httpx.Response(200, json={"summary":"Test","comments":[]}, request=httpx.Request("POST", url))

        pr = {"title": "t", "rules": [], "guidance": {}, "min_severity": "medium", "base_context": {},
              "snapshot": {"head": "o__r/abc"}, "exclude": ["gen/*"]}
        with patch("garmrr.services.pull_request.httpx.AsyncClient", Client):
            asyncio.run(pull_request.review(pr, []))
        self.assertEqual((captured["snapshot"], captured["exclude"]), ({"head": "o__r/abc"}, ["gen/*"]))
        del pr["snapshot"], pr["exclude"]
        with patch("garmrr.services.pull_request.httpx.AsyncClient", Client):
            asyncio.run(pull_request.review(pr, []))
        self.assertEqual((captured["snapshot"], captured["exclude"]), (None, []))


if __name__ == "__main__":
    unittest.main()
