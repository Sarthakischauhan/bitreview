"""One diagram of what the pull request changes. The agent gives steps, garmrr draws them."""

from garmrr.models.diagram import LIMITS, STEPS, mermaid


class Sketch:
    def __init__(self):
        self.diagram = None

    async def draw(self, kind=None, steps=None):
        if self.diagram:
            return "refused: one diagram per review"
        try:
            self.diagram = mermaid(kind, steps)
        except ValueError as error:
            return f"refused: {error}"
        return "accepted"

    def tool(self):
        from core_harness import Tool

        def text(name, words):
            return {"type": "string", "maxLength": LIMITS[name], "description": words}

        return Tool(self.draw, name="draw", description=(
            "Draw one small diagram of how the changed parts work together after this pull request. "
            "Give plain steps. Do not write Mermaid."
        ), parameters={
            "type": "object", "required": ["kind", "steps"], "properties": {
                "kind": {"type": "string", "enum": ["flow", "sequence"],
                         "description": "flow for how parts connect, sequence when the order of calls matters"},
                "steps": {"type": "array", "minItems": 2, "maxItems": STEPS, "items": {
                    "type": "object", "required": ["from", "to", "label", "changed"], "properties": {
                        "from": text("from", "Part that acts, named as in the code"),
                        "to": text("to", "Part it acts on"),
                        "label": text("label", "What happens, in a few words"),
                        "changed": {"type": "boolean", "description": "True if this pull request adds or changes it"},
                    }}},
            }})
