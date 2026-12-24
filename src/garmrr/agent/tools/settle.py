"""Close findings from earlier reviews once the code shows that they are fixed."""

from core_harness import Tool

from garmrr.agent.tools.report import check_evidence, evidence_schema


class Settler:
    def __init__(self, findings, cite):
        self.open, self.cite, self.fixed = {f["id"] for f in findings}, cite, []

    async def fixed_finding(self, id=None, evidence=None):
        try:
            if id not in self.open:
                raise ValueError(f"{id!r} is not in open_findings")
            await check_evidence(self.cite, evidence)
            if any(item["revision"] != "head" for item in evidence):
                raise ValueError("quote the fixed code from head")
        except (ValueError, TypeError, AttributeError) as error:
            return f"refused: {error}"
        self.open.remove(id)
        self.fixed.append(id)
        return "accepted"

    def tool(self):
        return Tool(self.fixed_finding, name="mark_fixed", description=(
            "Close one of open_findings because the pull request no longer has that bug. Refused unless the quoted line, "
            "which shows the fix, is in head."
        ), parameters={
            "type": "object", "required": ["id", "evidence"], "properties": {
                "id": {"type": "string", "description": "Its id in open_findings"},
                "evidence": evidence_schema("head"),
            }})
