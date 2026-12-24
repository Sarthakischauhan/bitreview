"""Turn plain steps into a Mermaid diagram. The agent never writes Mermaid, so it always renders."""

import re

from garmrr.models.text import redact

STEPS = 12
# Mermaid sketches flowcharts with rough.js. A version without this look draws them normally.
SKETCH = "---\nconfig:\n  look: handDrawn\n---\n"
LIMITS = {"from": 40, "to": 40, "label": 60}


def words(value, limit, name):
    """Keep only characters that mean nothing to Mermaid, Markdown or HTML."""
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{name} must be text of up to {limit} characters")
    text = " ".join(re.sub(r"[^\w\s.,/()'?!+=-]", " ", redact(value)).split())
    if not re.search(r"\w", text):
        raise ValueError(f"{name} must contain words")
    return text


def mermaid(kind, steps):
    """kind is flow or sequence. ValueError explains what to change."""
    if kind not in ("flow", "sequence"):
        raise ValueError("kind must be flow or sequence")
    if not isinstance(steps, list) or not 2 <= len(steps) <= STEPS or not all(isinstance(s, dict) for s in steps):
        raise ValueError(f"give 2 to {STEPS} steps")
    if not any(step.get("changed") is True for step in steps):
        raise ValueError("mark the steps this pull request changes, or skip the diagram")
    names, arrows = {}, []
    for step in steps:
        start, end, label = (words(step.get(k), limit, k) for k, limit in LIMITS.items())
        start, end = (names.setdefault(name, f"n{len(names)}") for name in (start, end))
        changed = step.get("changed") is True
        if kind == "flow":
            arrows.append(f'{start} {"==>" if changed else "-->"}|"{label}"| {end}')
        else:
            arrows.append(f'{start}{"->>" if changed else "-->>"}{end}: {label}')
    if kind == "flow":
        header, declared = SKETCH + "flowchart LR", [f'{key}["{name}"]' for name, key in names.items()]
    else:
        # A bare "end" would close a block, so names are padded with a non-breaking space.
        header, declared = "sequenceDiagram", [f"participant {key} as \u00a0{name}\u00a0" for name, key in names.items()]
    return "\n    ".join([header, *declared, *arrows])
