"""The review people read first. The agent chooses its form, garmrr only keeps it safe to post."""

from core_harness import Tool

from garmrr.models.markdown import fold, prose

REVIEW, BACKGROUND = 3000, 4000


class Writer:
    def __init__(self):
        self.text = None

    async def write_review(self, review=None, background=None):
        try:
            text = prose(review, REVIEW)
            if background:
                text += "\n\n" + fold("Background", prose(background, BACKGROUND))
        except ValueError as error:
            return f"refused: {error}"
        self.text = text
        return "accepted"

    def tool(self):
        return Tool(self.write_review, name="write_review", description=(
            "Write what the reviewer reads first, in Markdown and in the form that suits this pull request. "
            "Calling it again replaces the earlier text."
        ), parameters={
            "type": "object", "required": ["review"], "properties": {
                "review": {"type": "string", "maxLength": REVIEW, "description": (
                    "Text, lists, tables, quotes and code blocks work. Links, mentions, images, HTML and diagrams do not")},
                "background": {"type": "string", "maxLength": BACKGROUND, "description": "Optional, folded away. Same rules"},
            }})
