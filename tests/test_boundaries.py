"""Layer rules: models know nothing outside themselves, adapters wrap the outside, repositories own SQL."""

import ast
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


LAYERS = {
    "models": {"models"},
    "repositories": {"repositories"},
    "adapters": {"adapters", "models", "settings"},
    "agent": {"agent", "adapters", "models", "settings"},
    "services": {"services", "adapters", "repositories", "models", "settings"},
    "api": {"api", "agent", "services", "adapters", "repositories", "models", "settings"},
}


def area(module):
    """garmrr.agent.reviewer -> agent, garmrr -> ''."""
    parts = module.split(".")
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
    """`from garmrr.services import hosted` imports garmrr.services.hosted."""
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
        imported = {targets(t, a) for t, a, _ in self.modules["garmrr.services.pull_request"]}
        self.assertLessEqual({"garmrr.services.batching", "garmrr.services.sandbox"}, imported)

    def test_every_package_has_a_layer(self):
        packages = {p.name for p in (SRC / "garmrr").iterdir() if (p / "__init__.py").is_file()}
        self.assertEqual(packages, set(LAYERS))

    def test_imports_are_absolute(self):
        relative = [f"{n}:{line}" for n, imports in self.modules.items()
                    for target, _, line in imports if target.startswith("relative")]
        self.assertEqual(relative, [])

    def test_layers(self):
        for layer, allowed in LAYERS.items():
            self.assertEqual(self.violations({layer}, lambda dep, _: dep not in allowed), [])

    def test_agent_never_touches_github(self):
        bad = [name for name, imports in self.modules.items() if area(name) == "agent"
               for t, a, _ in imports if targets(t, a).startswith(("garmrr.adapters.github", "garmrr.adapters.coordinator"))]
        self.assertEqual(bad, [])

    def test_only_repositories_write_sql(self):
        for path in (SRC / "garmrr").rglob("*.py"):
            if path.parent.name != "repositories":
                self.assertNotRegex(path.read_text(), r"db\.execute|sqlite3", path)

    def test_only_the_sandbox_service_drives_sprites(self):
        users = {name for name, imports in self.modules.items() for t, a, _ in imports
                 if targets(t, a) == "garmrr.adapters.sandbox.sprites"}
        self.assertEqual(users, {"garmrr.services.sandbox", "garmrr.api.webhook"})  # The webhook starts the cleanup loop.

    def test_eval_code_stays_out_of_the_package(self):
        for path in (SRC / "garmrr").rglob("*.py"):
            self.assertNotRegex(path.read_text().lower(), r"cassette|import evals|from evals", path)

    def test_agent_imports_without_server(self):
        import subprocess
        import sys
        subprocess.run([sys.executable, "-c",
                        "import sys; sys.modules['core_server'] = None; "
                        "from garmrr.agent import review, answer; "
                        "assert callable(review) and callable(answer)"], check=True)

    def test_guest_modules_stand_alone(self):
        # These are copied into the sandbox, which has no garmrr package.
        for name in ("garmrr.agent.tools.files", "garmrr.adapters.sandbox.guest"):
            self.assertEqual(self.modules[name], [])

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
