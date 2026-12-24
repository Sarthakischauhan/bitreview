"""How a review looks and sounds on GitHub. Every playful word lives here, findings stay plain."""

import re
from html import escape

from garmrr.models.explanation import cell
from garmrr.models.text import redact

# The part of an overview that describes the pull request, so that a later review can keep it.
ABOUT = "<!-- garmrr-about -->", "<!-- /garmrr-about -->"
TAGS = {"high": "**High**", "medium": "**Medium**", "reproduced": "🎾 Reproduced", "fix-tested": "🦴 Fix tested"}
TAG_LINE = re.compile(rf"^(?:(?:{'|'.join(map(re.escape, TAGS.values()))})(?: · |$))+$\n?", re.M)
# models.dev logos are black, so dark mode shows the maker's GitHub picture instead.
DARK_LOGOS = {"openai": "openai", "anthropic": "anthropics", "google": "google-gemini", "xai": "xai-org",
              "vercel": "vercel", "openrouter": "OpenRouterTeam"}
SAME_MAKER = {"gemini": "google", "grok": "xai", "x-ai": "xai"}
SNIFFER = re.compile(r"\n*<sub>Sniffed out by .*</sub>\s*\Z")
FIELDS = ("path", "line", "side", "start_line", "start_side")
FEEDBACK = "👍 a finding to give Garmr a treat. 👎 it if there was no squirrel, and Garmr drops the scent."

FIXED = "<!-- garmrr-fixed -->"
UNSAFE = re.compile(r"@|://|www\.|[<>]", re.I)

HOW = ("Garmr checks open findings again on every push. To settle one yourself, resolve its thread or 👎 it, "
       "then comment `/garmrr`.")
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


def reply(text):
    """An answer in a thread. One with links, mentions or HTML is replaced as a whole."""
    text = redact(text)
    return "I couldn't produce a safe answer for this thread." if UNSAFE.search(text) else text


def fixed(sha):
    return f"{FIXED}\n🐾 **Fixed.** Garmr went back at `{sha[:7]}` and the scent is gone."


def tags(finding):
    names = [finding.get("severity"), finding.get("proven") and "reproduced", finding.get("tested") and "fix-tested"]
    return " · ".join(TAGS[n] for n in names if n in TAGS)


def logo(maker):
    maker = SAME_MAKER.get(maker, maker)
    image = f'<img src="https://models.dev/logos/{escape(maker)}.svg" width="14" height="14" alt="{escape(maker)}">'
    if account := DARK_LOGOS.get(maker):
        dark = f'<source media="(prefers-color-scheme: dark)" srcset="https://github.com/{account}.png?size=40">'
        return f"<picture>{dark}{image}</picture>"
    return image


def sniffer(model):
    """Which model found it. vercel:openai/gpt-5.4-mini shows the logo of its maker, OpenAI."""
    provider, _, name = model.partition(":")
    maker, _, short = name.rpartition("/")
    gateway = f" via {provider}" if maker else ""
    return f"<sub>Sniffed out by {logo(maker or provider)} {escape(short + gateway)}</sub>"


def plain(body):
    """A posted comment without its tags and model, for anything that reads it back."""
    return re.sub(r"\n{3,}", "\n\n", TAG_LINE.sub("", SNIFFER.sub("", body or ""))).strip()


def posted(path, line, body):
    """A finding as read back from its comment. Severity is None for comments from before tags existed."""
    line_of_tags = TAG_LINE.search(body or "")
    shown = line_of_tags[0] if line_of_tags else ""
    return dict(path=path, line=line, body=plain(body),
                severity=next((level for level in ("high", "medium") if TAGS[level] in shown), None),
                proven=TAGS["reproduced"] in shown, tested=TAGS["fix-tested"] in shown)


def inline(finding):
    """The title stays first, because it identifies the finding in later reviews."""
    title, _, rest = finding["body"].partition("\n\n")
    body = "\n\n".join(filter(None, (title, tags(finding), rest, finding.get("model") and sniffer(finding["model"]))))
    if finding["line"] is None:
        return dict(path=finding["path"], subject_type="file", body=body)
    return dict({k: finding[k] for k in FIELDS if k in finding}, body=body)


def headline(findings, reviewed, partial, known):
    if findings:
        return f"## 🐾 Garmr dug up {len(findings)} open bug{'s' * (len(findings) != 1)}"
    if not known:
        return "## 🐾 Garmr found no new bugs"
    if reviewed and partial:
        return "## 🐾 Garmr found no bugs in the part it got to sniff"
    if reviewed:
        return "## 🐾 Garmr sniffed around and found no bugs"
    return "## 🐾 Garmr had nothing to sniff"


def table(findings):
    rows = [f"| {tags(f).replace(' · ', '<br>').replace(' ', '&nbsp;')} | {cell(f['body'].partition(chr(10))[0].strip('*'))} "
            f"| `{cell(f['path'].replace('`', ''))}{'' if f['line'] is None else ':' + str(f['line'])}` |" for f in findings]
    return "\n".join(["| | Bug | Where |", "| --- | --- | --- |", *rows])


def about(body):
    """The summary and explanation shown in an overview, or two Nones."""
    found = re.search(f"{re.escape(ABOUT[0])}\n(.*?)\n{re.escape(ABOUT[1])}", body or "", re.S)
    summary, _, explanation = found[1].partition("\n\n") if found else ("", "", "")
    return summary or None, explanation or None


def overview(marker, findings, summary, explanation, reviewed, partial, coverage, verdict=None, known=True):
    """The one comment that is kept up to date: the verdict, what changes, every open finding, the small print.

    known is False when GitHub could not say which earlier findings are still open.
    """
    parts = [f"{marker}\n{headline(findings, reviewed, partial, known)}", VERDICTS.get(verdict)]
    if summary:
        parts.append("\n".join([ABOUT[0], "\n\n".join(filter(None, (summary, explanation))), ABOUT[1]]))
    if findings:
        parts += [table(findings), FEEDBACK]
    return "\n\n".join(filter(None, [*parts, f"<sub>{' · '.join(coverage)}</sub>"]))
