"""A pull request diff with every row numbered, as the agent sees it."""

import re

IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp", ".ico")
UNOPENED = "image, content not shown"
EMPTY = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"  # Git's id for a file without content.


def notice(file):
    """What to say about a file that GitHub lists without any changed line, or None if that hides something.

    Deleted and empty files have nothing left to read, and an image cannot run. Any other binary could, so it stays
    unreviewed. A large text file has no patch either, but GitHub counts its changed lines.
    """
    if file.get("patch") or file.get("changes"):
        return None
    status = file.get("status")
    if status == "removed":
        return "deleted, it had no lines to show"
    if file.get("sha") == EMPTY:
        return f"{status}, the file is empty"
    if status and file["filename"].lower().endswith(IMAGES):
        return f"{UNOPENED}: {status}"
    return None


def changes(files):
    """Number every diff row. Anchors map (path, line, side) of a changed line to its hunk's first line.

    A file without lines, such as one that was only renamed, has one anchor with line None for the whole file.
    """
    patches, anchors = [], {}
    for file in files:
        path, lines, old, new = file["filename"], [], None, None
        for row in file.get("patch", "").split("\n"):
            match = re.match(r"^@@ -(\d+)[0-9,]* \+(\d+)", row)
            if match:
                old = old_start = int(match[1])
                new = new_start = int(match[2])
            elif new is not None and row.startswith("-"):
                anchors[path, old, "LEFT"] = old_start
                row = f"{old} {row}"
                old += 1
            elif new is not None and row.startswith((" ", "+")):
                if row.startswith("+"):
                    anchors[path, new, "RIGHT"] = new_start
                else:
                    old += 1
                row = f"{new} {row}"
                new += 1
            lines.append(row)
        if new is None:
            anchors[path, None, "RIGHT"] = None
        patches.append([path, lines])
    return patches, anchors


SHOWN_ROWS = 12  # Enough of a fix to recognize it. The reply links to the rest.


def squash(text):
    return " ".join(text.split())


def edits(files):
    """The lines that some commits added and removed. Lines only moved within a file or indented are in neither."""
    gained, lost = set(), set()
    for file in files:
        rows = (file.get("patch") or "").split("\n")
        new, old = ({squash(row[1:]) for row in rows if row.startswith(sign)} for sign in "+-")
        gained |= new - old
        lost |= old - new
    return gained, lost


def shown_fix(files, finding, evidence):
    """The changed lines that settled a finding: around the quoted code if that is new, else around the line that is gone.

    Returns the path, a changed line in head if there is one, and the rows of the patch. None if no patch shows it.
    """
    gained, lost = edits(files)
    blocks = [(file["filename"], block) for file in files for block in changed_blocks(file.get("patch") or "")]
    real = {"+": gained, "-": lost}
    # Long source lines are clipped when read, so compare only their start.
    quoted = [(item["path"], "+", squash(item["code"].strip().splitlines()[0])[:200]) for item in evidence]
    for path, sign, code in [*quoted, (finding["path"], "-", (finding.get("code") or "")[:200])]:
        for block in (block for name, block in blocks if name == path and code):
            for at, (number, row) in enumerate(block):
                text = squash(row[1:])
                if row[0] == sign and text[:200] == code and text in real[sign]:
                    number = number or next((n for n, _ in block if n), None)
                    first = max(0, min(at - SHOWN_ROWS // 2, len(block) - SHOWN_ROWS))
                    return dict(path=path, line=number, rows=[r[:200] for _, r in block[first:first + SHOWN_ROWS]])
    return None


def changed_blocks(patch):
    """Runs of added and removed rows, each row with its line in head. A removed row has none."""
    blocks, new, inside = [], 0, False
    for row in patch.split("\n"):
        if hunk := re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", row):
            new, inside = int(hunk[1]), False
        elif row[:1] in ("+", "-"):
            if not inside:
                blocks.append([])
            blocks[-1].append((new if row[0] == "+" else None, row))
            new, inside = new + (row[0] == "+"), True
        elif row[:1] == " ":
            new, inside = new + 1, False
    return blocks


def patch_lines(patches):
    """Source text visible in the numbered patches, keyed by (path, revision, line)."""
    found = {}
    for path, rows in patches:
        for row in rows:
            if match := re.match(r"^(\d+) ([ +-])(.*)", row):
                found[path, "base" if match[2] == "-" else "head", int(match[1])] = match[3]
    return found


def fitting(files, room):
    """Split files into those whose patches fit in this many characters together, and the rest. None means no limit."""
    shown, rest = [], []
    for file in files:
        size = len(file.get("patch") or "")
        (shown if room is None or size <= room else rest).append(file)
        if room is not None and size <= room:
            room -= size
    return shown, rest


def review_input(pr, files, rest=()):
    """What the agent is told first, and every line that can hold a comment. rest are changed files it has to open."""
    patches = changes(files)[0]
    anchors = changes([*files, *rest])[1]
    data = dict(
        title=pr["title"],
        description=(pr.get("body") or "")[:3000],
        patches=patches,
        rules=pr.get("rules", []),
        guidance=pr.get("guidance", {}),
        already_reported=pr.get("prior", []),
        rejected_feedback=pr.get("rejected", []),
    )
    if rest:
        data["more_files"] = [dict(path=f["filename"], rows=len(f["patch"].split("\n"))) for f in rest]
    if pr.get("available_labels"):
        data["available_labels"] = pr["available_labels"]
    if pr.get("open_findings"):
        data["open_findings"] = [
            {k: f[k] for k in ("id", "path", "line", "body", "replies") if k in f} for f in pr["open_findings"]]
    if pr.get("focus"):
        data["focus"] = pr["focus"]
    if pr.get("so_far"):
        data["so_far"] = pr["so_far"]
    return data, anchors
