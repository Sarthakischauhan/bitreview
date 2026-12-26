"""The only way a finding gets out. Refusals tell the agent what to fix."""

import asyncio

from core_harness import Tool

from garmrr.models import evidence
from garmrr.models.comment import comment, heading
from garmrr.models.proof import SHOWN, Fix, Proof, describe, exit_code, script, verdict

OPTIONAL = {"side", "start_line", "suggestion", "test"}


class Prover:
    """Runs the test of a finding in the sandbox. What the runs prove is up to models/proof.py."""

    def __init__(self, shell):
        self.shell, self.proofs, self.lock = shell, {}, asyncio.Lock()

    async def run(self, script, fresh):
        try:
            return await self.shell(script, fresh=fresh)
        except TimeoutError as error:
            if str(error):  # The sandbox itself is out of time.
                raise
            return "exit=124"  # A process left in the background held the output open.

    async def prove(self, command, path=None, content=None):
        """Run a test twice on both revisions. ValueError says why it shows no bug."""
        if not isinstance(command, str) or not command.strip() or len(command) > 2000:
            raise ValueError("the command of a test must be 1 to 2000 characters")
        if (path is None) != (content is None):
            raise ValueError("a test needs path and content together")
        if path is not None and (path.startswith("/") or ".." in path.split("/") or len(content) > 20000):
            raise ValueError("the path of a test must stay in the repository and its content under 20000 characters")
        key = command, path, content
        if key in self.proofs:  # Reported again, with another suggestion for example.
            return self.proofs[key]
        async with self.lock:
            runs = {"head": [], "base": []}
            for n, revision in enumerate(("head", "base", "head", "base")):
                # The agent may have edited its copy, so a proof starts from a clean one.
                runs[revision].append(await self.run(script(revision, command, path, content or ""), fresh=n == 0))
        proven, reason = verdict(*([exit_code(out) for out in runs[r]] for r in ("head", "base")))
        if not proven:
            raise ValueError(reason + "".join(f"\n\n{r} output:\n{runs[r][0][-SHOWN:].strip()}" for r in ("head", "base")))
        self.proofs[key] = Proof(describe(command, content), command, path, content)
        return self.proofs[key]

    async def fixes(self, proof, fix):
        """Rerun a proof with the fix applied. Return (works, output), or (None, "") if it could not run."""
        if proof.path == fix.path:
            return None, ""  # The test would overwrite the fix.
        async with self.lock:
            out = await self.run(script("head", proof.command, proof.path, proof.content or "", fix), fresh=True)
        code = exit_code(out)
        # A timeout or a killed sandbox says nothing about the fix.
        return (None, "") if code in (None, 124, 125, 137) else (code == 0, out[-SHOWN:].strip())


class Reporter:
    def __init__(self, anchors, cite, prover=None, prior=(), min_severity=None, found=None):
        """found(finding) is awaited for each accepted finding."""
        self.anchors, self.cite, self.prover, self.found = anchors, cite, prover, found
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
        if self.found:
            await self.found(result)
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
