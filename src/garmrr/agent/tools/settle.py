"""Close findings from earlier reviews: the bug was fixed, or it never was one. Each needs a reason people can read."""

from core_harness import Tool

from garmrr.agent.tools.files import is_test
from garmrr.agent.tools.report import check_evidence, evidence_schema
from garmrr.models.diff import edits, squash
from garmrr.models.text import sanitize

REASON_CHARS = 600


class Settler:
    def __init__(self, findings, cite):
        self.open, self.cite, self.settled = {f["id"]: f for f in findings}, cite, []

    async def settle(self, id=None, outcome=None, reason=None, evidence=None):
        try:
            if id not in self.open:
                raise ValueError(f"{id!r} is not in open_findings")
            if outcome not in ("fixed", "not_a_bug"):
                raise ValueError("outcome must be fixed or not_a_bug")
            if not isinstance(reason, str) or not reason.strip() or len(reason) > REASON_CHARS:
                raise ValueError(f"reason must be 1 to {REASON_CHARS} characters")
            await check_evidence(self.cite, evidence)
            if any(item["revision"] != "head" for item in evidence):
                raise ValueError("quote code from head")
            if outcome == "not_a_bug" and self.open[id].get("proven"):
                raise ValueError("a test reproduced this bug, so it was one")
            if outcome == "fixed" and not changed(self.open[id], evidence):
                raise ValueError("nothing you quoted changed since the finding, and a new test fixes nothing. Quote a whole line "
                                 "of the change that fixes it. If the code was right all along, the outcome is not_a_bug. If "
                                 "only its indentation changed, leave the finding open")
        except (ValueError, TypeError, AttributeError) as error:
            return f"refused: {error}"
        finding = self.open.pop(id)
        self.settled.append(dict(id=id, outcome=outcome, reason=sanitize(reason.strip()), evidence=counted(finding, evidence)))
        return "accepted"

    def tool(self):
        return Tool(self.settle, name="settle", description=(
            "Close one of open_findings. Refused if the quoted code is not in head, or if the outcome is fixed and neither "
            "the quoted code nor the line the finding is about changed since."
        ), parameters={
            "type": "object", "required": ["id", "outcome", "reason", "evidence"], "properties": {
                "id": {"type": "string", "description": "Its id in open_findings"},
                "outcome": {"type": "string", "enum": ["fixed", "not_a_bug"], "description":
                            "fixed if a later change stops the bug, not_a_bug if the finding was wrong"},
                "reason": {"type": "string", "description":
                           "What convinced you, in one to three plain sentences for the people in the thread"},
                "evidence": evidence_schema("head"),
            }})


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
