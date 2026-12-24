"""How a review looks and sounds on GitHub. Every playful word lives here, findings stay plain."""

import re

TAGS = {"high": "**High**", "medium": "**Medium**", "reproduced": "🎾 Reproduced", "fix-tested": "🦴 Fix tested"}
TAG_LINE = re.compile(rf"^(?:(?:{'|'.join(map(re.escape, TAGS.values()))})(?: · |$))+$\n?", re.M)
FIELDS = ("path", "line", "side", "start_line", "start_side")
FEEDBACK = "👍 a finding to give Garmr a treat. 👎 it if there was no squirrel, and Garmr drops the scent."

HOW = "Resolve a thread or 👎 a finding to settle it, then comment `/garmrr`."
VERDICTS = {
    "safe": "✅ **Looks safe to merge.** Every changed file was reviewed and no findings are open.",
    "call": f"🤔 **Your call.** Only medium findings are open. {HOW}",
    "block": f"⛔ **Fix before merging.** At least one high finding is open. {HOW}",
    "unsure": "🔍 **Can't say if it is safe to merge.** Part of this pull request could not be checked.",
}

HELP = """Garmr knows these tricks. Start a PR comment or a reply to a finding with one:

| Command | Trick | What it does |
| --- | --- | --- |
| `/garmrr review` | `/garmrr fetch` | Review commits added since the last review |
| `/garmrr full` | `/garmrr sniff` | Review the whole PR diff |
| `/garmrr pause` | `/garmrr sit` | Stop automatic reviews on this PR |
| `/garmrr resume` | `/garmrr walk` | Start them again |
| `/garmrr help` | `/garmrr speak` | Show this list |

`/garmrr` alone fetches too, and `/garmr` works as a shorter alias."""


def failure(kind, reason):
    """What to tell the pull request when no attempts are left."""
    what, again = {
        "review": ("finish this review", "comment `/garmrr`"),
        "chat": ("answer a reply", "send the reply again"),
    }[kind]
    if reason == "quota":
        why = f"The model account is out of quota. Add credit or raise its spend limit, then {again}."
    else:
        why = f"It failed three times, and the garmrr logs say why. To try again, {again}."
    return f"## 🐾 Garmr couldn't {what}\n\n{why}"


def tags(finding):
    names = [finding.get("severity"), finding.get("proven") and "reproduced", finding.get("tested") and "fix-tested"]
    return " · ".join(TAGS[n] for n in names if n in TAGS)


def plain(body):
    """A posted comment without its tags, for anything that reads it back."""
    return re.sub(r"\n{3,}", "\n\n", TAG_LINE.sub("", body or "")).strip()


def severity(body):
    """The severity a posted comment shows, or None if it is from before tags existed."""
    line = TAG_LINE.search(body or "")
    return next((level for level in ("high", "medium") if line and TAGS[level] in line[0]), None)


def inline(finding):
    """The title stays first, because it identifies the finding in later reviews."""
    title, _, rest = finding["body"].partition("\n\n")
    body = "\n\n".join(filter(None, (title, tags(finding), rest)))
    if finding["line"] is None:
        return dict(path=finding["path"], subject_type="file", body=body)
    return dict({k: finding[k] for k in FIELDS if k in finding}, body=body)


def headline(findings, reviewed, partial, verdict=None):
    if findings:
        return f"## 🐾 Garmr dug up {len(findings)} bug{'s' * (len(findings) != 1)}"
    if verdict in ("call", "block"):  # Earlier findings are still open.
        return "## 🐾 Garmr found no new bugs"
    if reviewed and partial:
        return "## 🐾 Garmr found no bugs in the part it got to sniff"
    if reviewed:
        return "## 🐾 Garmr sniffed around and found no bugs"
    return "## 🐾 Garmr had nothing to sniff"


def cell(text):
    return text.replace("|", "\\|")


def table(findings):
    rows = [f"| {tags(f).replace(' · ', '<br>').replace(' ', '&nbsp;')} | {cell(f['body'].partition(chr(10))[0].strip('*'))} "
            f"| `{cell(f['path'].replace('`', ''))}{'' if f['line'] is None else ':' + str(f['line'])}` |" for f in findings]
    return "\n".join(["| | Bug | Where |", "| --- | --- | --- |", *rows])


def drawing(diagram):
    return f"```mermaid\n{diagram}\n```\n<sub>Thick or solid arrows are what this PR changes.</sub>"


def overview(marker, findings, summary, diagram, reviewed, partial, coverage, verdict=None):
    """The review body: what changed, what was found, then the small print."""
    parts = [f"{marker}\n{headline(findings, reviewed, partial, verdict)}", VERDICTS.get(verdict), summary, diagram and drawing(diagram)]
    if findings:
        parts += [table(findings), FEEDBACK]
    return "\n\n".join(filter(None, [*parts, f"<sub>{' · '.join(coverage)}</sub>"]))
