"""How a review looks and sounds on GitHub. Every playful word lives here, findings stay plain."""

import re

SEVERITY = {"high": "🔴 High", "medium": "🟡 Medium"}
SEVERITY_LINE = re.compile(rf"^(?:{'|'.join(SEVERITY.values())})$\n?", re.M)
FIELDS = ("path", "line", "side", "start_line", "start_side")
FEEDBACK = "👍 a finding to give Garmr a treat. 👎 it if there was no squirrel, and Garmr drops the scent."

HELP = """Garmr knows these tricks. Post one as a whole top-level PR comment:

| Command | Trick | What it does |
| --- | --- | --- |
| `/garmrr review` | `/garmrr fetch` | Review commits added since the last review |
| `/garmrr full` | `/garmrr sniff` | Review the whole PR diff |
| `/garmrr pause` | `/garmrr sit` | Stop automatic reviews on this PR |
| `/garmrr resume` | `/garmrr walk` | Start them again |
| `/garmrr help` | `/garmrr speak` | Show this list |

`/garmrr` alone fetches too, and `/garmr` works as a shorter alias."""


def plain(body):
    """A posted comment without its severity line, for anything that reads it back."""
    return re.sub(r"\n{3,}", "\n\n", SEVERITY_LINE.sub("", body or "")).strip()


def inline(finding):
    """The title stays first, because it identifies the finding in later reviews."""
    title, _, rest = finding["body"].partition("\n\n")
    body = "\n\n".join(filter(None, (title, SEVERITY.get(finding.get("severity")), rest)))
    return dict({k: finding[k] for k in FIELDS if k in finding}, body=body)


def headline(findings, reviewed, partial):
    if findings:
        return f"## 🐾 Garmr dug up {len(findings)} bug{'s' * (len(findings) != 1)}"
    if reviewed and partial:
        return "## 🐾 Garmr found no bugs in the part it got to sniff"
    if reviewed:
        return "## 🐾 Garmr sniffed around and found no bugs"
    return "## 🐾 Garmr had nothing to sniff"


def cell(text):
    return text.replace("|", "\\|")


def table(findings):
    rows = [f"| {SEVERITY.get(f.get('severity'), '').replace(' ', '&nbsp;')} | {cell(f['body'].partition(chr(10))[0].strip('*'))} "
            f"| `{cell(f['path'].replace('`', ''))}:{f['line']}` |" for f in findings]
    return "\n".join(["| | Bug | Where |", "| --- | --- | --- |", *rows])


def drawing(diagram):
    return f"```mermaid\n{diagram}\n```\n<sub>Thick or solid arrows are what this PR changes.</sub>"


def overview(marker, findings, summaries, diagrams, reviewed, partial, coverage):
    """The review body: what changed, what was found, then the small print."""
    changes = summaries if len(summaries) == 1 else [f"- {s}" for s in summaries]
    parts = [f"{marker}\n{headline(findings, reviewed, partial)}", "\n".join(changes)]
    parts += map(drawing, diagrams)
    if findings:
        parts += [table(findings), FEEDBACK]
    return "\n\n".join(filter(None, [*parts, f"<sub>{' · '.join(coverage)}</sub>"]))
