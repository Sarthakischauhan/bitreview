"""Where code goes and how files are named, as AGENTS.md says it."""

import ast
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


LAYERS = {
    "models": {"models"},
    "repositories": {"repositories"},
    "adapters": {"adapters", "models", "settings"},
    "agent": {"agent", "adapters", "models", "settings"},  # Of the adapters only tracing, see below.
    "services": {"services", "agent", "adapters", "repositories", "models", "settings"},
    "cli": {"cli", "services", "adapters", "repositories", "models", "settings"},
    "api": {"api", "services", "adapters", "repositories", "models", "settings"},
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
    """`from garmrr.services import jobs` imports garmrr.services.jobs."""
    if alias:
        path = SRC.joinpath(*target.split("."), alias)
        if path.with_suffix(".py").is_file() or (path / "__init__.py").is_file():
            return f"{target}.{alias}"
    return target


class Boundaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = modules()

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
        self.assertLessEqual({"garmrr.services.review", "garmrr.services.threads"}, imported)

    def test_every_package_has_a_layer(self):
        packages = {p.name for p in (SRC / "garmrr").iterdir() if (p / "__init__.py").is_file()}
        self.assertEqual(packages, set(LAYERS))

    def test_only_the_app_and_its_settings_sit_outside_a_layer(self):
        self.assertEqual({p.name for p in (SRC / "garmrr").glob("*.py")}, {"__init__.py", "app.py", "settings.py"})

    def test_files_are_named_after_what_they_hold(self):
        # Not after a role such as responder or helper. The two exceptions are outside systems.
        vague = re.compile(r"(helpers?|utils?|common|misc|[a-z]{2,}[eo]rs?)$")
        names = [p.stem for p in (SRC / "garmrr").rglob("*.py") if p.stem not in ("docker", "coordinator")]
        self.assertEqual([name for name in names if vague.search(name)], [])

    def test_a_tool_file_is_named_after_its_tool(self):
        for path in (SRC / "garmrr" / "agent" / "tools").glob("*.py"):
            if path.stem not in ("__init__", "files"):  # files.py holds every tool that reads the repository.
                self.assertIn(f'name="{path.stem}"', path.read_text(), path)

    def test_an_addon_file_is_named_after_its_addon(self):
        for path in (SRC / "garmrr" / "agent" / "addons").glob("*.py"):
            if path.stem != "__init__":
                self.assertRegex(path.read_text(), rf"class {path.stem.title()}\((Persistence)?Addon\)", path)

    def test_imports_are_absolute(self):
        relative = [f"{n}:{line}" for n, imports in self.modules.items()
                    for target, _, line in imports if target.startswith("relative")]
        self.assertEqual(relative, [])

    def test_layers(self):
        for layer, allowed in LAYERS.items():
            self.assertEqual(self.violations({layer}, lambda dep, _: dep not in allowed), [])

    def test_the_agent_is_prompts_skills_tools_addons_and_the_file_that_runs_them(self):
        held = {p.name for p in (SRC / "garmrr" / "agent").iterdir() if p.name != "__pycache__"}
        self.assertEqual(held, {"README.md", "__init__.py", "addons", "agent.py", "prompts", "skills", "tools"})

    def test_the_agent_reaches_only_tracing(self):
        # So no GitHub, no credentials and no sandbox. What it may read and run is handed to it.
        used = {targets(t, a) for name, imports in self.modules.items() if area(name) == "agent"
                for t, a, _ in imports if t.startswith("garmrr.adapters")}
        self.assertEqual(used, {"garmrr.adapters.tracing"})

    def test_every_layer_has_a_readme_that_names_its_files(self):
        for layer in LAYERS:
            folder = SRC / "garmrr" / layer
            text = (folder / "README.md").read_text()
            for path in folder.iterdir():
                if path.name not in ("__init__.py", "__pycache__", "README.md"):
                    self.assertIn(f"`{path.name}{'/' * path.is_dir()}`", text, folder)

    def test_services_do_real_work(self):
        # Wording, parsing and rules touch nothing outside the process, so they belong in models.
        for name, imports in self.modules.items():
            if name.startswith("garmrr.services."):
                self.assertTrue({area(targets(t, a)) for t, a, _ in imports} & {"adapters", "agent", "repositories"}, name)

    def test_services_leave_http_and_the_environment_to_others(self):
        for path in (SRC / "garmrr" / "services").glob("*.py"):
            self.assertNotRegex(path.read_text(), r"import httpx|os\.(environ|getenv)|\bapi\.(get|post|put|patch|delete)\(", path)

    def test_the_command_line_leaves_http_to_adapters(self):
        for path in (SRC / "garmrr" / "cli").glob("*.py"):
            self.assertNotRegex(path.read_text(), r"import (httpx|requests|urllib)", path)

    def test_only_repositories_write_sql(self):
        for path in (SRC / "garmrr").rglob("*.py"):
            if path.parent.name != "repositories":
                self.assertNotRegex(path.read_text(), r"db\.execute|sqlite3", path)

    def test_only_the_sandbox_service_drives_sprites(self):
        users = {name for name, imports in self.modules.items() for t, a, _ in imports
                 if targets(t, a) == "garmrr.adapters.sandbox.sprites"}
        self.assertEqual(users, {"garmrr.services.sandbox"})

    def test_eval_code_stays_out_of_the_package(self):
        for path in (SRC / "garmrr").rglob("*.py"):
            self.assertNotRegex(path.read_text().lower(), r"cassette|import evals|from evals", path)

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
        found = modules()
        names = set(found)
        graph = {
            name: {targets(t, a) for t, a, _ in imports if not t.startswith("relative")} & names
            for name, imports in found.items()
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
