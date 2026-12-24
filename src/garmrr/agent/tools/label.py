"""Labels for the pull request, only from the ones the repository already has."""

MOST = 3


class Labeler:
    def __init__(self, available):
        self.names = {item["name"].casefold(): item["name"] for item in available}
        self.picked = []

    async def label(self, names=None):
        if self.picked:
            return "refused: labels are already chosen"
        if not isinstance(names, list) or not names or len(names) > MOST or not all(isinstance(n, str) for n in names):
            return f"refused: give a list of 1 to {MOST} label names"
        unknown = [n for n in names if n.casefold() not in self.names]
        if unknown:
            return f"refused: {', '.join(unknown)} not in available_labels"
        self.picked = list(dict.fromkeys(self.names[n.casefold()] for n in names))
        return "accepted"

    def tool(self):
        from core_harness import Tool

        return Tool(self.label, name="label", description=(
            "Choose labels for this pull request from available_labels."
        ), parameters={
            "type": "object", "required": ["names"], "properties": {
                "names": {"type": "array", "minItems": 1, "maxItems": MOST, "items": {"type": "string"},
                          "description": "Names exactly as in available_labels"},
            }})
