"""The diff of one changed file. garmrr keeps track of what did not fit in the first message and nobody opened."""

from core_harness import Tool

from garmrr.models.diff import changes

CHARS = 28000  # Below what Symphony keeps of a tool result.
ROW = 4000


def parts(row, most):
    """Split a very long line, such as minified code, so that all of it can be read. Later parts start with …"""
    if len(row) <= most or most < 2:
        return [row]
    return [row[:most], *("…" + row[at:at + most - 1] for at in range(most, len(row), most - 1))]


class ReadDiff:
    def __init__(self, files, rest, limit=None):
        """rest are the files that the first message only lists."""
        self.room = min(CHARS, max(1, limit - 200)) if limit else CHARS
        self.rows = {path: [part for row in rows for part in parts(row, min(ROW, self.room))] for path, rows in changes(files)[0]}
        self.hidden = {file["filename"]: set(range(len(self.rows[file["filename"]]))) for file in rest}

    @property
    def unread(self):
        """Files with rows that were never shown."""
        return [path for path, rows in self.hidden.items() if rows]

    async def read_diff(self, path=None, start=1):
        if path is None:
            return self.following()
        if path not in self.rows:
            return f"error: {path} is not a changed file"
        if type(start) is not int or not 1 <= start <= len(self.rows[path]):
            return f"error: start must be 1 to {len(self.rows[path])}"
        shown, size = [], 0
        for n, row in enumerate(self.rows[path][start - 1:], start - 1):
            if shown and size + len(row) > self.room:
                shown.append(f"[{len(self.rows[path])} rows in all. Continue with start={n + 1}]")
                break
            shown.append(row)
            size += len(row) + 1
            self.hidden.get(path, set()).discard(n)
        return "\n".join(shown)

    def following(self):
        """As many rows that nobody has seen as fit, from one file after another."""
        shown, size = [], 0
        for path in self.unread:
            name = f"=== {path}"
            for n in sorted(self.hidden[path]):
                rows = [row for row in (name, self.rows[path][n]) if row]
                size += sum(len(row) + 1 for row in rows)
                if shown and size > self.room:
                    return "\n".join([*shown, f"[{len(self.unread)} files left. Call read_diff without a path again]"])
                shown += rows
                name = None
                self.hidden[path].discard(n)
        return "\n".join(shown) or "Every diff has been shown"

    def tool(self):
        return Tool(self.read_diff, name="read_diff", parallel=True, description=(
            "Read diffs with the line numbers that report needs. Without a path you get the next ones that nobody has read, many "
            "files at a time. Files in patches are already shown."
        ), parameters={"type": "object", "properties": {
            "path": {"type": "string", "description": "One changed file, to read it first or again"},
            "start": {"type": "integer", "minimum": 1, "description": "First row to show, for a long diff. Default 1"},
        }})
