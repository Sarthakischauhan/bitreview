"""The only way a finding gets out. Refusals tell the agent what to fix."""

from garmrr.models.comment import comment, heading

NEARBY = 2
OPTIONAL = {"side", "start_line", "suggestion", "proof"}


def squash(text):
    return " ".join(text.split())


class Reporter:
    def __init__(self, anchors, cite, prover=None, prior=(), min_severity=None):
        self.anchors, self.cite, self.prover = anchors, cite, prover
        self.known = {(p.get("path"), heading(p.get("body") or "")) for p in prior}
        self.min_severity = min_severity
        self.comments, self.rejected = [], []

    async def check(self, finding):
        proof = finding.get("proof")
        proofs = self.prover.proofs if self.prover else {}
        if proof is not None and proof not in proofs:
            raise ValueError(f"proof {proof!r} does not exist. Use an id that prove returned, or omit it")
        if self.min_severity == "high" and finding.get("severity") != "high":
            raise ValueError("this repository only wants high severity findings")
        await self.check_evidence(finding.get("evidence"))
        result = comment(finding, self.anchors, proofs.get(proof))
        key = finding["path"], heading(result["body"])
        if key in self.known:
            raise ValueError("already reported")
        self.known.add(key)
        return result

    async def check_evidence(self, evidence):
        if not isinstance(evidence, list) or not evidence:
            raise ValueError("cite at least one line of code as evidence")
        for item in evidence:
            path, revision, line, code = (item.get(k) for k in ("path", "revision", "line", "code"))
            if revision not in ("head", "base") or type(line) is not int or line < 1 or not str(code or "").strip():
                raise ValueError("evidence needs path, revision (head or base), line and code")
            found = await self.cite(path, revision, max(1, line - NEARBY), line + NEARBY)
            # Long source lines are clipped when read, so compare only their start.
            wanted = squash(str(code).strip().splitlines()[0])[:200]
            if not any(wanted in squash(text) for text in found.values()):
                shown = found.get(line)
                raise ValueError(f"{path}@{revision}:{line} does not contain that code"
                                 + (f". It reads: {shown.strip()}" if shown is not None else ""))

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
        from core_harness import Tool

        text = lambda words: {"type": "string", "description": words}  # noqa: E731
        number = lambda words: {"type": "integer", "minimum": 1, "description": words}  # noqa: E731
        revision = {"type": "string", "enum": ["head", "base"]}
        return Tool(self.report, name="report", description=(
            "Report one bug introduced by this pull request. Refused if the line did not change, "
            "the evidence does not match the source or the proof id does not exist."
        ), parameters={
            "type": "object",
            "required": ["path", "line", "severity", "title", "explanation", "fix", "evidence"],
            "properties": {
                "path": text("Changed file to comment on"),
                "line": number("Changed line, as numbered in the patches"),
                "side": dict(revision, description="head for an added line (default), base for a removed line"),
                "start_line": number("First line of the range, in the same head hunk. Omit for one line"),
                "severity": {"type": "string", "enum": ["high", "medium"]},
                "title": text("What breaks, in one short sentence"),
                "explanation": text("When it happens, what goes wrong and who is affected, in plain sentences"),
                "fix": text("The smallest change that solves it"),
                "suggestion": text("Exact replacement for the added lines in the range, only if small and certain"),
                "proof": text("Id returned by prove"),
                "evidence": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "required": ["path", "revision", "line", "code"], "properties": {
                        "path": text("File"), "revision": revision, "line": number("Line"),
                        "code": text("That line, copied exactly"),
                    }}},
            },
        })
