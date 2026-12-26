"""Whether a test shows a bug: it passes on base and fails on the pull request. garmrr decides, not the model."""

import asyncio
import base64
import re
import shlex
from dataclasses import dataclass

from garmrr.models.markdown import fold
from garmrr.models.text import redact

SHOWN = 3000


@dataclass
class Proof:
    text: str  # Markdown for the comment.
    command: str
    path: str | None
    content: str | None


@dataclass
class Fix:
    """Replace lines first to last of a file in the pull request."""

    path: str
    first: int
    last: int
    content: str


def unpack(content):
    return f"printf %s {base64.b64encode(content.encode()).decode()} | base64 -d"


def script(revision, command, path, content, fix=None):
    """Every run gets a fresh copy, so one attempt cannot leave files behind for the next."""
    steps = [f"rm -rf ../proof && cp -a ../{revision} ../proof && cd ../proof"]
    if fix:
        name = shlex.quote("./" + fix.path)
        lines = fix.content + "\n" * bool(fix.content)
        # Overwriting in place keeps the file's mode, so scripts stay executable.
        steps.append(f"{{ head -n {fix.first - 1} {name} && {unpack(lines)} && tail -n +{fix.last + 1} {name}; }} "
                     f"> ../fixed && cat ../fixed > {name}")
    if path:
        name = shlex.quote("./" + path)
        steps.append(f'mkdir -p "$(dirname {name})" && {unpack(content)} > {name}')
    return " && ".join(steps) + " || exit 125\n" + command


def exit_code(output):
    match = re.search(r"exit=(\d+)\s*\Z", output)
    return int(match[1]) if match else None


def verdict(head, base):
    """Return (proven, reason) from two exit codes per revision."""
    if head[0] != head[1] or base[0] != base[1]:
        return False, "flaky: repeated runs gave different results"
    broken = {None: "no exit code", 124: "timed out", 137: "was killed", 125: "could not be set up",
              126: "could not run", 127: "command not found"}
    for name, code in (("the pull request", head[0]), ("base", base[0])):
        if code in broken:
            return False, f"inconclusive: {broken[code]} on {name}"
    if head[0] and not base[0]:
        return True, "proven: passes on base and fails on the pull request"
    if not head[0]:
        return False, "not reproduced: passes on the pull request"
    return False, ("fails on both versions: the bug is not new, the test needs something the sandbox lacks, "
                   "or it covers code that base does not have")


class Prover:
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
        self.proofs[key] = Proof(self.describe(command, content), command, path, content)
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

    def describe(self, command, content):
        """Markdown for the comment. Fenced text cannot mention, link or render HTML."""
        lines = redact(command if content is None else f"{content.rstrip()}\n\n$ {command}")
        note = "This passes on the base branch and fails on this pull request."
        if "```" not in lines and "~~~" not in lines and len(lines) <= 3000:
            note += f"\n\n```\n{lines}\n```"
        return fold("How it was reproduced", note)
