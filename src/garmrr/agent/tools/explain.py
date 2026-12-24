"""What changes in behavior and where to look first. The agent gives the facts, garmrr lays them out."""

from garmrr.models.explanation import CHANGES, PLACES, TEXT, explanation


class Explainer:
    def __init__(self, paths, so_far):
        self.paths, self.so_far, self.text = paths, so_far, None

    async def explain(self, changes=None, check_first=None):
        try:
            self.text = explanation(changes, check_first or [], self.known)
        except ValueError as error:
            return f"refused: {error}"
        return "accepted"

    def known(self, path):
        """A path from this part of the pull request, or one that an earlier part already pointed to."""
        return path in self.paths or f"`{path}`" in self.so_far

    def tool(self):
        from core_harness import Tool

        def text(words):
            return {"type": "string", "maxLength": TEXT, "description": words}

        return Tool(self.explain, name="explain", description=(
            "Show how behavior changes and where a reviewer should look first. Calling it again replaces the earlier one."
        ), parameters={
            "type": "object", "required": ["changes"], "properties": {
                "changes": {"type": "array", "minItems": 1, "maxItems": CHANGES, "items": {
                    "type": "object", "required": ["before", "after"], "properties": {
                        "before": text("What happened before this pull request"),
                        "after": text("What happens now in the same situation"),
                    }}},
                "check_first": {"type": "array", "maxItems": PLACES, "items": {
                    "type": "object", "required": ["path", "why"], "properties": {
                        "path": {"type": "string", "description": "A file this pull request changes"},
                        "why": text("The question to answer there"),
                    }}},
            }})
