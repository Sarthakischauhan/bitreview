"""Lay out how behavior changes and where to look first."""

from garmrr.models.text import sanitize

CHANGES, PLACES, TEXT = 4, 3, 200


def words(item, name):
    value = item.get(name) if isinstance(item, dict) else None
    if not isinstance(value, str) or not value.strip() or len(value) > TEXT:
        raise ValueError(f"{name} must be text of up to {TEXT} characters")
    return " ".join(sanitize(value).split())


def cell(text):
    return text.replace("|", "\\|")


def explanation(changes, places, known):
    """known says whether a path belongs to the pull request. ValueError explains what to change."""
    if not isinstance(changes, list) or not 1 <= len(changes) <= CHANGES:
        raise ValueError(f"give 1 to {CHANGES} changes")
    if not isinstance(places, list) or len(places) > PLACES:
        raise ValueError(f"give at most {PLACES} places to check first")
    rows = [f"| {cell(words(c, 'before'))} | {cell(words(c, 'after'))} |" for c in changes]
    parts = ["\n".join(["| Before | After |", "| --- | --- |", *rows])]
    listed = []
    for place in places:
        why = words(place, "why")
        if not isinstance(place.get("path"), str) or not known(place["path"]):
            raise ValueError("path must be a file this pull request changes")
        listed.append(f"- `{place['path'].replace('`', '')}`: {why}")
    if listed:
        parts.append("\n".join(["**Check first**", "", *listed]))
    return "\n\n".join(parts)
