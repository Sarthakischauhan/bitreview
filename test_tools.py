import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import repo_tools
from repo_tools import RepoTools, resolve, snapshot_from_files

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
            with self.subTest(rg=rg), patch("repo_tools.shutil.which", return_value=rg):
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
        with patch("repo_tools.SNAPSHOT_ROOT", str(self.root)):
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


if __name__ == "__main__":
    unittest.main()
