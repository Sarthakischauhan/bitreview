"""The only way a finding gets out. Refusals tell the agent what to fix."""

from core_harness import Tool

from garmrr.models import evidence
from garmrr.models.comment import comment, heading
from garmrr.models.proof import Fix

OPTIONAL = {"side", "start_line", "suggestion", "test"}


class Reporter:
    def __init__(self, anchors, cite, prover=None, prior=(), min_severity=None):
        self.anchors, self.cite, self.prover = anchors, cite, prover
        self.known = {(p.get("path"), heading(p.get("body") or "")) for p in prior}
        self.min_severity = min_severity
        self.comments, self.rejected = [], []

    async def check(self, finding):
        test = finding.pop("test", None)
        if test is not None and self.prover is None:
            raise ValueError("there is no sandbox to run a test in. Leave test out and cite the code")
        if self.min_severity == "high" and finding.get("severity") != "high":
            raise ValueError("this repository only wants high severity findings")
        await evidence.check(self.cite, finding.get("evidence"))
        result, proof = comment(finding, self.anchors), None
        if finding["happens"] not in ("ordinary", "rare"):
            raise ValueError("happens must be ordinary or rare")
        if finding["happens"] == "rare" and finding["severity"] == "high" and test is None:
            raise ValueError("a rare bug is medium unless a test reproduces it")
        name = finding["path"], heading(result["body"])
        if name in self.known:
            raise ValueError("already reported")
        if test is not None:  # Last, because it takes the longest.
            proof = await self.prover.prove(**{k: v for k, v in test.items() if v})
            result = comment(finding, self.anchors, proof.text)
        result["tested"] = await self.check_fix(finding, proof)
        self.known.add(name)
        return result

    async def check_fix(self, finding, proof):
        """A suggestion for a reproduced bug has to make its test pass."""
        if proof is None or finding.get("suggestion") is None:
            return False
        last = finding["line"]
        fix = Fix(finding["path"], finding.get("start_line") or last, last, finding["suggestion"])
        works, output = await self.prover.fixes(proof, fix)
        if works is False:
            raise ValueError("the test still fails with your suggestion applied. Correct it or leave it out."
                             f"\n\n{output}")
        return bool(works)

    async def report(self, **finding):
        # Some models fill in every field. A blank one means omitted, and a blank suggestion would delete code.
        finding = {k: v for k, v in finding.items() if v or k not in OPTIONAL}
        try:
            result = await self.check(finding)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            reason = str(error) if isinstance(error, ValueError) else f"malformed finding ({error})"
            self.rejected.append(dict(path=finding.get("path"), line=finding.get("line"), reason=reason))
            return "refused: " + reason
        self.comments.append(result)
        return "accepted"

    def tool(self):
        text = lambda words: {"type": "string", "description": words}  # noqa: E731
        number = lambda words: {"type": "integer", "minimum": 1, "description": words}  # noqa: E731
        revision = {"type": "string", "enum": ["head", "base"]}
        test = {"test": {
            "type": "object", "required": ["command"], "description": (
                "A test that shows the bug. garmrr runs it on clean copies of base and the pull request, and refuses the finding "
                "unless it passes on base and fails here. Changes you made with bash are gone after that"),
            "properties": {
                "command": text("For example: python -m pytest -q test_proof.py"),
                "path": text("Repository-relative path of a test file to write first"),
                "content": text("Content of that file"),
            }}} if self.prover else {}
        return Tool(self.report, name="report", description=(
            "Report one bug introduced by this pull request. Refused, with the reason, if the line did not change, "
            "the evidence does not match the source, or a rare bug without a test is called high."
        ), parameters={
            "type": "object",
            "required": ["path", "line", "severity", "happens", "title", "explanation", "fix", "evidence"],
            "properties": {
                "path": text("Changed file to comment on"),
                "line": number("Changed line, as numbered in the patches. Use 1 for a file without numbered lines"),
                "side": dict(revision, description="head for an added line (default), base for a removed line"),
                "start_line": number("First line of the range, in the same head hunk. Omit for one line"),
                "severity": {"type": "string", "enum": ["high", "medium"], "description": (
                    "high: loses or corrupts data, opens a security hole or breaks a main path. medium: everything else")},
                "happens": {"type": "string", "enum": ["ordinary", "rare"], "description": (
                    "ordinary: normal use reaches it. rare: it also takes a crash, a restart or unlucky timing")},
                "title": text("What breaks, in one short sentence"),
                "explanation": text("When it happens, what goes wrong and who is affected, in plain sentences"),
                "fix": text("The smallest change that solves it"),
                "suggestion": text("Code the author can apply with one click. Replaces every line from start_line to line, so "
                                   "include them all with their indentation"),
                **test,
                "evidence": evidence.schema("head", "base"),
            },
        })
