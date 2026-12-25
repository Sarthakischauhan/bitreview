"""The only way a finding gets out. Refusals tell the agent what to fix."""

from core_harness import Tool

from garmrr.agent.tools.prove import Fix
from garmrr.models.comment import comment, heading

NEARBY = 2
OPTIONAL = {"side", "start_line", "suggestion", "proof"}


def squash(text):
    return " ".join(text.split())


async def check_evidence(cite, evidence):
    """ValueError unless every quoted line really is in the source."""
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("cite at least one line of code as evidence")
    for item in evidence:
        path, revision, line, code = (item.get(k) for k in ("path", "revision", "line", "code"))
        if revision not in ("head", "base") or type(line) is not int or line < 1 or not str(code or "").strip():
            raise ValueError("evidence needs path, revision (head or base), line and code")
        found = await cite(path, revision, max(1, line - NEARBY), line + NEARBY)
        # Long source lines are clipped when read, so compare only their start.
        wanted = squash(str(code).strip().splitlines()[0])[:200]
        if not any(wanted in squash(text) for text in found.values()):
            shown = found.get(line)
            raise ValueError(f"{path}@{revision}:{line} does not contain that code"
                             + (f". It reads: {shown.strip()}" if shown is not None else ""))


def evidence_schema(*revisions):
    return {"type": "array", "minItems": 1, "items": {
        "type": "object", "required": ["path", "revision", "line", "code"], "properties": {
            "path": {"type": "string", "description": "File"},
            "revision": {"type": "string", "enum": list(revisions)},
            "line": {"type": "integer", "minimum": 1, "description": "Line"},
            "code": {"type": "string", "description": "That line, copied exactly"},
        }}}


class Reporter:
    def __init__(self, anchors, cite, prover=None, prior=(), min_severity=None):
        self.anchors, self.cite, self.prover = anchors, cite, prover
        self.known = {(p.get("path"), heading(p.get("body") or "")) for p in prior}
        self.min_severity = min_severity
        self.comments, self.rejected = [], []

    async def check(self, finding):
        key = finding.get("proof")
        proofs = self.prover.proofs if self.prover else {}
        if key is not None and key not in proofs:
            raise ValueError(f"proof {key!r} does not exist. Use an id that prove returned, or omit it")
        if self.min_severity == "high" and finding.get("severity") != "high":
            raise ValueError("this repository only wants high severity findings")
        await check_evidence(self.cite, finding.get("evidence"))
        proof = proofs.get(key)
        result = comment(finding, self.anchors, proof and proof.text)
        if finding["happens"] not in ("ordinary", "rare"):
            raise ValueError("happens must be ordinary or rare")
        if finding["happens"] == "rare" and finding["severity"] == "high" and proof is None:
            raise ValueError("a rare bug is medium unless prove reproduced it")
        name = finding["path"], heading(result["body"])
        if name in self.known:
            raise ValueError("already reported")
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
        return Tool(self.report, name="report", description=(
            "Report one bug introduced by this pull request. Refused if the line did not change, "
            "the evidence does not match the source, the proof id does not exist or a rare bug without a proof is called high."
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
                "proof": text("Id returned by prove"),
                "evidence": evidence_schema("head", "base"),
            },
        })
