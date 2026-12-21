"""Package boundaries: the agent never touches GitHub credentials, the worker reaches the agent only over HTTP."""

import ast
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


def area(module):
    """garmrr.harness.orchestrator -> harness, garmrr.contract -> contract, garmrr -> ''."""
    parts = module.split(".")
    if len(parts) > 2 and parts[1] == "client":
        return ".".join(parts[1:3])
    return parts[1] if len(parts) > 1 else ""


def modules():
    """Every module under src/garmrr with the garmrr modules and names it imports, lazy imports included."""
    found = {}
    for path in sorted((SRC / "garmrr").rglob("*.py")):
        parts = path.relative_to(SRC).with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        imports = []
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Import):
                imports += [(a.name, None, node.lineno) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    imports.append((f"relative import level {node.level}", None, node.lineno))
                    continue
                for a in node.names:
                    imports.append((node.module, a.name, node.lineno))
        found[name] = [
            (target, alias, line) for target, alias, line in imports
            if target.split(".")[0] == "garmrr" or target.startswith("relative")
        ]
    return found


def targets(target, alias):
    """`from garmrr.harness import review` imports garmrr.harness.orchestrator; `from garmrr.config import x` imports config."""
    if alias:
        path = SRC.joinpath(*target.split("."), alias)
        if path.with_suffix(".py").is_file() or (path / "__init__.py").is_file():
            return f"{target}.{alias}"
    return target


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.modules = modules()

    def violations(self, source_areas, forbidden):
        bad = []
        for name, imports in self.modules.items():
            if area(name) not in source_areas:
                continue
            for target, alias, line in imports:
                imported = area(targets(target, alias))
                if forbidden(imported, area(name)):
                    bad.append(f"{name}:{line} imports {targets(target, alias)}")
        return bad

    def test_scanner_sees_imports(self):
        self.assertIn("garmrr.jobs.pipeline", self.modules)
        imported = {targets(t, a) for t, a, _ in self.modules["garmrr.jobs.pipeline"]}
        self.assertIn("garmrr.config", imported)
        lazy = {targets(t, a) for t, a, _ in self.modules["garmrr.harness.orchestrator"]}
        self.assertIn("garmrr.harness.tools.repository", lazy)

    def test_imports_are_absolute(self):
        relative = [f"{n}:{line}" for n, imports in self.modules.items()
                    for target, _, line in imports if target.startswith("relative")]
        self.assertEqual(relative, [])

    def test_harness_only_uses_sandbox_client(self):
        allowed = {"harness", "review", "settings", "observability", "contract", "client.sandbox"}
        self.assertEqual(self.violations({"harness"}, lambda dep, _: dep not in allowed), [])
        self.assertEqual(self.violations({"review"}, lambda dep, _: dep not in {"review", "contract"}), [])

    def test_workers_and_clients_do_not_import_harness(self):
        areas = {"jobs", "client.github", "client.sandbox", "client.reviewer"}
        self.assertEqual(self.violations(areas, lambda dep, _: dep == "harness"), [])

    def test_harness_imports_without_server(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, "-c",
                        "import sys; sys.modules['core_server'] = None; "
                        "from garmrr.harness import review, answer; "
                        "assert callable(review) and callable(answer)"], check=True)

    def test_repository_tools_import_only_contract(self):
        for target, alias, _ in self.modules["garmrr.harness.tools.repository"]:
            self.assertEqual(targets(target, alias), "garmrr.contract")

    def test_contract_imports_nothing_from_garmrr(self):
        bad = self.violations({"contract"}, lambda imported, _: True)
        self.assertEqual(bad, [])

    def test_eval_is_a_leaf(self):
        bad = self.violations({"eval"}, lambda imported, own: imported not in {"harness", "review", "config", "settings", "contract", own})
        self.assertEqual(bad, [])
        others = {area(n) for n in self.modules} - {"eval"}
        bad = self.violations(others, lambda imported, _: imported == "eval")
        self.assertEqual(bad, [])

    def test_no_private_names_across_packages(self):
        bad = []
        for name, imports in self.modules.items():
            for target, alias, line in imports:
                full = targets(target, alias)
                if area(full) == area(name):
                    continue
                names = full.split(".")[1:] + ([alias] if alias else [])
                if any(n.startswith("_") for n in names):
                    bad.append(f"{name}:{line} imports {full}" + (f" name {alias}" if alias else ""))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()


class Cycles(unittest.TestCase):
    def test_no_import_cycles(self):
        graph = {
            name: {targets(t, a) for t, a, _ in imports if not t.startswith("relative")} & set(modules())
            for name, imports in modules().items()
        }
        state = {}

        def visit(name, trail):
            if state.get(name) == "open":
                self.fail("import cycle: " + " -> ".join(trail + [name]))
            if state.get(name) == "done":
                return
            state[name] = "open"
            for target in sorted(graph[name]):
                if target != name and not name.startswith(target + "."):
                    visit(target, trail + [name])
            state[name] = "done"

        for name in sorted(graph):
            visit(name, [])
