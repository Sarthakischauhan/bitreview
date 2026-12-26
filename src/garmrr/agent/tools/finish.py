"""What the agent hands in at the end: the text people read first, labels, and earlier findings to close."""

from core_harness import Tool

from garmrr.agent.tools.files import is_test
from garmrr.models.diff import edits, squash
from garmrr.models.evidence import check, schema
from garmrr.models.markdown import fold, prose
from garmrr.models.text import sanitize

REVIEW, BACKGROUND, REASON = 3000, 4000, 600
MOST_LABELS = 3


class Finish:
    """Keeps every part that is right, so a refusal only names what to send again."""

    def __init__(self, cite, labels=(), findings=(), unread=tuple):
        """unread() lists the changed files whose diff nobody has read to the end."""
        self.cite, self.unread = cite, unread
        self.names = {item["name"].casefold(): item["name"] for item in labels}
        self.open = {f["id"]: f for f in findings}
        self.review, self.labels, self.settled = None, [], []

    async def finish(self, review=None, background=None, labels=None, close=None):
        wrong = []
        for part in (self.write(review, background), self.label(labels), *map(self.settle, close or ()), self.cover()):
            try:
                await part
            except (ValueError, TypeError, AttributeError) as error:
                wrong.append(str(error))
        return f"refused: {'; '.join(wrong)}. Everything else is saved" if wrong else "accepted"

    async def write(self, review, background):
        if review is None and self.review:
            return
        text = prose(review, REVIEW)
        if background:
            text += "\n\n" + fold("Background", prose(background, BACKGROUND))
        self.review = text

    async def cover(self):
        if left := len(self.unread()):
            raise ValueError(f"{left} changed files are unread. Call read_diff without a path until none are left, report what "
                             "you find, then finish again")

    async def label(self, names):
        if names is None:
            return
        if not isinstance(names, list) or len(names) > MOST_LABELS or not all(isinstance(n, str) for n in names):
            raise ValueError(f"labels must be a list of at most {MOST_LABELS} names")
        if unknown := [n for n in names if n.casefold() not in self.names]:
            raise ValueError(f"labels: {', '.join(unknown)} not in available_labels")
        self.labels = list(dict.fromkeys(self.names[n.casefold()] for n in names))

    async def settle(self, item):
        id, outcome, reason, evidence = (item.get(k) for k in ("id", "outcome", "reason", "evidence"))
        if any(done["id"] == id for done in self.settled):
            return
        try:
            if id not in self.open:
                raise ValueError("not in open_findings")
            finding = self.open[id]
            if outcome not in ("fixed", "not_a_bug"):
                raise ValueError("outcome must be fixed or not_a_bug")
            if not isinstance(reason, str) or not reason.strip() or len(reason) > REASON:
                raise ValueError(f"reason must be 1 to {REASON} characters")
            await check(self.cite, evidence)
            if any(quote["revision"] != "head" for quote in evidence):
                raise ValueError("quote code from head")
            if outcome == "not_a_bug" and finding.get("proven"):
                raise ValueError("a test reproduced this bug, so it was one")
            if outcome == "fixed" and not changed(finding, evidence):
                raise ValueError("nothing you quoted changed since the finding, and a new test fixes nothing. Quote a whole line "
                                 "of the change that fixes it. If the code was right all along, the outcome is not_a_bug. If "
                                 "only its indentation changed, leave the finding open")
        except ValueError as error:
            raise ValueError(f"{id}: {error}") from None
        self.settled.append(dict(id=id, outcome=outcome, reason=sanitize(reason.strip()), evidence=counted(finding, evidence)))

    def tool(self):
        text = lambda words, **more: {"type": "string", "description": words, **more}  # noqa: E731
        properties = {
            "review": text("What the reader sees first, in the form that suits this pull request. Lists, tables, quotes and code "
                           "blocks work. Links, mentions, images, HTML and diagrams do not", maxLength=REVIEW),
            "background": text("Optional, folded away. Same rules", maxLength=BACKGROUND),
        }
        if self.names:
            properties["labels"] = {"type": "array", "maxItems": MOST_LABELS, "items": {"type": "string"},
                                    "description": "Names from available_labels that clearly describe the whole pull request"}
        if self.open:
            properties["close"] = {"type": "array", "description": "Entries of open_findings that you are sure are settled",
                                   "items": {
                "type": "object", "required": ["id", "outcome", "reason", "evidence"], "properties": {
                    "id": text("Its id in open_findings"),
                    "outcome": {"type": "string", "enum": ["fixed", "not_a_bug"], "description":
                                "fixed if a later change stops the bug, not_a_bug if the finding was wrong"},
                    "reason": text("What convinced you, in one to three plain sentences for the people in the thread"),
                    "evidence": schema("head"),
                }}}
        return Tool(self.finish, name="finish", description=(
            "Hand in the review when you are done looking. Findings go through report, not here. "
            "Calling it again replaces the text and the labels."
        ), parameters={"type": "object", "required": ["review"], "properties": properties})


def counted(finding, evidence):
    """The quotes that can show a fix. A test cannot, unless the finding is about that test."""
    return [item for item in evidence if item["path"] == finding["path"] or not is_test(item["path"])]


def changed(finding, evidence):
    """Whether the quoted code is new since the finding, or the line it is about is gone. True if GitHub could not say."""
    if finding.get("since") is None:
        return True
    gained, lost = edits(finding["since"])
    # Long source lines are clipped when read, so compare only their start.
    quoted = {squash(item["code"].strip().splitlines()[0])[:200] for item in counted(finding, evidence)}
    return finding.get("code") in lost or not quoted.isdisjoint(line[:200] for line in gained)
