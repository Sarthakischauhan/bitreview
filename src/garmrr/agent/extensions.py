"""Symphony owns skill validation and session storage. Only bundled skills are trusted."""

from functools import lru_cache
from pathlib import Path


@lru_cache
def catalog():
    from coding_agent.addons.skills.models import SkillSource
    from coding_agent.addons.skills.registry import SkillRegistry

    registry, problems = SkillRegistry.discover([SkillSource("garmrr", Path(__file__).parent / "skills")])
    if problems:
        raise RuntimeError("Invalid bundled review skill")
    return {skill.name: skill.path.read_text(encoding="utf-8") for skill in registry.skills}


def specialize(system, data):
    focuses = {r["focus"] for r in data["plan"]["risks"]}
    return "\n\n".join([system, *(body for name, body in sorted(catalog().items()) if name in focuses)])


def addons(directory):
    if not directory:
        return []
    from coding_agent.addons.persistence.jsonl import JsonlPersistence
    from core_harness import PersistenceAddon

    store = JsonlPersistence(directory)
    store.client = "garmrr"
    return [PersistenceAddon(store)]
