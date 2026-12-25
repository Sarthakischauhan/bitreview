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


def patch_lines(patches):
    """Source text visible in the numbered patches, keyed by (path, revision, line)."""
    found = {}
    for path, rows in patches:
        for row in rows:
            if match := re.match(r"^(\d+) ([ +-])(.*)", row):
                found[path, "base" if match[2] == "-" else "head", int(match[1])] = match[3]
    return found


def review_input(pr, files):
    patches, anchors = changes(files)
    data = dict(
        title=pr["title"],
        description=(pr.get("body") or "")[:3000],
        patches=patches,
        rules=pr.get("rules", []),
        guidance=pr.get("guidance", {}),
        base_context=pr.get("base_context", {}),
        already_reported=pr.get("prior", []),
        rejected_feedback=pr.get("rejected", []),
    )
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
