"""Close findings from earlier reviews: the code no longer has the bug, or it never did."""

from core_harness import Tool

from garmrr.agent.tools.files import is_test
from garmrr.agent.tools.report import check_evidence, evidence_schema


class Settler:
    def __init__(self, findings, cite):
        self.open, self.cite, self.closed = {f["id"]: f for f in findings}, cite, {}

    async def check(self, id, outcome, evidence):
        if id not in self.open:
            raise ValueError(f"{id!r} is not in open_findings")
        if outcome not in ("fixed", "mistaken"):
            raise ValueError("outcome must be fixed or mistaken")
        await check_evidence(self.cite, evidence)
        if any(item["revision"] != "head" for item in evidence):
            raise ValueError("quote the code from head")
        finding = self.open[id]
        if outcome == "mistaken" and finding.get("proven"):
            raise ValueError("a test reproduced this bug, so it was not a mistake")
        if outcome == "fixed" and finding.get("changed") is not None:
            deleted = finding["changed"].get(finding["path"]) == []
            if not deleted and not any(self.changed(finding, item) for item in evidence):
                raise ValueError("the code you quoted has not changed since this was reported, and a new test fixes nothing. "
                                 "Quote the change that fixed it. If it never was a bug, the outcome is mistaken")

    def changed(self, finding, item):
        path, line = item["path"], item["line"]
        if path not in finding["changed"] or (is_test(path) and path != finding["path"]):
            return False
        lines = finding["changed"][path]
        return lines is None or any(line in hunk for hunk in lines)

    async def close_finding(self, id=None, outcome=None, evidence=None):
        try:
            await self.check(id, outcome, evidence)
        except (ValueError, TypeError, AttributeError) as error:
            return f"refused: {error}"
        del self.open[id]
        self.closed[id] = outcome
        return "accepted"

    def tool(self):
        return Tool(self.close_finding, name="close_finding", description=(
            "Close one of open_findings. Refused unless the quoted lines are in head. For a fix, one of them must be in or "
            "next to a change made since the finding was reported."
        ), parameters={
            "type": "object", "required": ["id", "outcome", "evidence"], "properties": {
                "id": {"type": "string", "description": "Its id in open_findings"},
                "outcome": {"type": "string", "enum": ["fixed", "mistaken"], "description": (
                    "fixed: a later change removed the bug. mistaken: the code already prevented it when it was reported")},
                "evidence": evidence_schema("head"),
            }})
