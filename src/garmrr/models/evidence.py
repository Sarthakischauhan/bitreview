"""Code the agent quotes to back up what it says. A quote counts only if the source really has it."""

from garmrr.models.diff import squash

NEARBY = 2


async def check(cite, evidence):
    """ValueError unless every quoted line really is in the source."""
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("cite at least one line of code as evidence")
    for item in evidence:
        path, revision, line, code = (item.get(k) for k in ("path", "revision", "line", "code"))
        if revision not in ("head", "base") or type(line) is not int or line < 1 or not str(code or "").strip():
            raise ValueError("evidence needs path, revision (head or base), line and code")
        found = await cite(path, revision, max(1, line - NEARBY), line + NEARBY)
        # Long source lines are clipped when read, so compare only their start.
        wanted = squash(str(code).strip().splitlines()[0])[:200]
        if not any(wanted in squash(text) for text in found.values()):
            shown = found.get(line)
            raise ValueError(f"{path}@{revision}:{line} does not contain that code"
                             + (f". It reads: {shown.strip()}" if shown is not None else ""))


def schema(*revisions):
    return {"type": "array", "minItems": 1, "items": {
        "type": "object", "required": ["path", "revision", "line", "code"], "properties": {
            "path": {"type": "string", "description": "File"},
            "revision": {"type": "string", "enum": list(revisions)},
            "line": {"type": "integer", "minimum": 1, "description": "Line"},
            "code": {"type": "string", "description": "That line, copied exactly"},
        }}}
