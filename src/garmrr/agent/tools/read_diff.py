"""The changed files that did not fit in the first message. garmrr keeps track of what nobody opened."""

from core_harness import Tool

from garmrr.models.diff import changes

CHARS = 28000  # Below what Symphony keeps of a tool result.
ROW = 4000


class ReadDiff:
    def __init__(self, files, limit=None):
        self.rows = dict(changes(files)[0])
        self.hidden = {path: set(range(len(rows))) for path, rows in self.rows.items()}
        self.room = min(CHARS, limit - 200) if limit else CHARS

    @property
    def unread(self):
        """Files with rows that were never shown."""
        return [path for path, rows in self.hidden.items() if rows]

    async def read_diff(self, path=None, start=1):
        if path not in self.rows:
            return f"error: {path} is not in more_files"
        if type(start) is not int or not 1 <= start <= len(self.rows[path]):
            return f"error: start must be 1 to {len(self.rows[path])}"
        shown, size = [], 0
        for n, row in enumerate(self.rows[path][start - 1:], start - 1):
            text = row if len(row) <= ROW else row[:ROW] + " …"
            if shown and size + len(text) > self.room:
                shown.append(f"[{len(self.rows[path])} rows in all. Continue with start={n + 1}]")
                break
            shown.append(text)
            size += len(text) + 1
            if text is row:
                self.hidden[path].discard(n)
        return "\n".join(shown)

    def tool(self):
        return Tool(self.read_diff, name="read_diff", parallel=True, description=(
            "Read the diff of one of more_files, with the line numbers that report needs."
        ), parameters={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "A path from more_files"},
            "start": {"type": "integer", "minimum": 1, "description": "First row to show, for a long diff. Default 1"},
        }})
