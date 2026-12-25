"""How a review looks and sounds on GitHub. Every playful word lives here, findings stay plain."""

import re
from html import escape

from garmrr.models.markdown import fold
from garmrr.models.text import redact

# The part of an overview that describes the pull request, so that a later review can keep it.
ABOUT = "<!-- garmrr-about -->", "<!-- /garmrr-about -->"
# The notice that a review is running. The finished overview replaces it.
STARTED = "<!-- garmrr-started -->", "<!-- /garmrr-started -->"
CHIPS = "https://raw.githubusercontent.com/Sarthakischauhan/garmrr/main/assets/chips/"
LABELS = {"high": "High", "medium": "Medium", "reproduced": "Reproduced", "fix-tested": "Fix tested"}
CHIP_LINE = re.compile(rf'^<img src="{re.escape(CHIPS)}.*$\n?', re.M)
# Open pull requests still have findings from before the chips.
OLD_TAGS = {"high": "**High**", "medium": "**Medium**", "reproduced": "🎾 Reproduced", "fix-tested": "🦴 Fix tested"}
OLD_LINE = re.compile(rf"^(?:(?:{'|'.join(map(re.escape, OLD_TAGS.values()))})(?: · |$))+$\n?", re.M)
OLD_MODEL = re.compile(r"\n*<sub>Sniffed out by .*</sub>\s*\Z")
# models.dev logos are black, so dark mode shows the maker's GitHub picture instead.
DARK_LOGOS = {"openai": "openai", "anthropic": "anthropics", "google": "google-gemini", "xai": "xai-org",
              "vercel": "vercel", "openrouter": "OpenRouterTeam"}
SAME_MAKER = {"gemini": "google", "grok": "xai", "x-ai": "xai"}
FIELDS = ("path", "line", "side", "start_line", "start_side")
FIXED = "<!-- garmrr-fixed -->"
WITHDRAWN = "<!-- garmrr-withdrawn -->"
UNSAFE = re.compile(r"@|://|www\.|[<>]", re.I)

BLOCKED = "Fix the high findings before merging."
TREATS = "👍 a finding to give Garmr a treat. 👎 it if there was no squirrel, and Garmr drops the scent."
SETTLE = ("Garmr checks open findings again on every push. To settle one yourself, resolve its thread or 👎 it, "
          "then comment `/garmrr`.")

HELP = """Garmr knows these tricks. Start a PR comment or a reply to a finding with one:

| Command | Trick | What it does |
| --- | --- | --- |
| `/garmrr review` | `/garmrr fetch` | Review commits added since the last review |
| `/garmrr full` | `/garmrr sniff` | Review the whole PR diff |
| `/garmrr pause` | `/garmrr sit` | Stop automatic reviews on this PR |
| `/garmrr resume` | `/garmrr walk` | Start them again |
| `/garmrr help` | `/garmrr speak` | Show this list |

Add what to look at after a review command, such as `/garmrr focus on error handling`.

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


def closed(outcome, sha):
    """What to say in the thread of a finding that is settled."""
    if outcome == "mistaken":
        return f"{WITHDRAWN}\n🐾 **Withdrawn.** Garmr looked again at `{sha[:7]}`. This was a false scent, not a bug."
    return f"{FIXED}\n🐾 **Fixed.** Garmr went back at `{sha[:7]}` and the scent is gone."


def chips(finding):
    names = [finding.get("severity"), finding.get("proven") and "reproduced", finding.get("tested") and "fix-tested"]
    return " ".join(f'<img src="{CHIPS}{n}.svg" alt="{LABELS[n]}" height="20">' for n in names if n in LABELS)


def logo(maker):
    maker = SAME_MAKER.get(maker, maker)
    image = f'<img src="https://models.dev/logos/{escape(maker)}.svg" width="14" height="14" alt="{escape(maker)}">'
    if account := DARK_LOGOS.get(maker):
        dark = f'<source media="(prefers-color-scheme: dark)" srcset="https://github.com/{account}.png?size=40">'
        return f"<picture>{dark}{image}</picture>"
    return image


def model_chip(model):
    """vercel:openai/gpt-5.4-mini shows the logo of its maker, OpenAI."""
    provider, _, name = model.partition(":")
    maker, _, short = name.rpartition("/")
    gateway = f" via {provider}" if maker else ""
    return f"<kbd>{logo(maker or provider)} {escape(short + gateway)}</kbd>"


def plain(body):
    """A posted comment without its chips, for anything that reads it back."""
    for extra in (CHIP_LINE, OLD_MODEL, OLD_LINE):
        body = extra.sub("", body or "")
    return re.sub(r"\n{3,}", "\n\n", body).strip()


def posted(path, line, body):
    """A finding as read back from its comment. Severity is None if the comment does not show one."""
    shown = "".join(m[0] for pattern in (CHIP_LINE, OLD_LINE) if (m := pattern.search(body or "")))
    has = {name: f"{CHIPS}{name}.svg" in shown or OLD_TAGS[name] in shown for name in LABELS}
    return dict(path=path, line=line, body=plain(body), severity=next((s for s in ("high", "medium") if has[s]), None),
                proven=has["reproduced"], tested=has["fix-tested"])


def inline(finding):
    """The title stays first, because it identifies the finding in later reviews."""
    title, _, rest = finding["body"].partition("\n\n")
    row = " ".join(filter(None, (chips(finding), finding.get("model") and model_chip(finding["model"]))))
    body = "\n\n".join(filter(None, (title, row, rest)))
    if finding["line"] is None:
        return dict(path=finding["path"], subject_type="file", body=body)
    return dict({k: finding[k] for k in FIELDS if k in finding}, body=body)


def count(number, noun):
    return f"{number} {noun}{'s' * (number != 1)}"


def headline(verdict, findings, reviewed, known):
    """The one line that says how it went."""
    bugs = count(len(findings), "open bug")
    if verdict == "safe":
        return "All clear, safe to merge"
    if verdict == "block":
        return f"{bugs} to fix before merging"
    if verdict == "call":
        return f"{bugs}, your call"
    if not reviewed and not findings:
        return "Nothing to sniff here"
    return f"{bugs if findings else 'No bugs found' if known else 'No new bugs found'}, but some of this went unchecked"


def cell(text):
    return text.replace("|", "\\|")


def table(findings):
    rows = [f"| {chips({'severity': f['severity']})} | {cell(f['body'].partition(chr(10))[0].strip('*'))} "
            f"| `{cell(f['path'].replace('`', ''))}{'' if f['line'] is None else ':' + str(f['line'])}` |" for f in findings]
    return "\n".join(["| | Bug | Where |", "| --- | --- | --- |", *rows])


def about(body):
    """What the agent wrote in an overview, or None."""
    found = re.search(f"{re.escape(ABOUT[0])}\n(.*?)\n{re.escape(ABOUT[1])}", body or "", re.S)
    return found and found[1]


def notes(sha, since, reviewed, warnings, closed, skipped, excluded, images, patches_only, patchy, known):
    """What the review covers, and every reason that something went unchecked."""
    fixed, mistaken = closed.count("fixed"), closed.count("mistaken")
    covers = f"Covers `{sha[:7]}`: {count(reviewed, 'file')}" + (f" changed since `{since[:7]}`" if since else "")
    return [covers, *warnings, *(text for applies, text in (
        (images, f"Did not open {count(images, 'image')}"),
        (fixed, f"{count(fixed, 'earlier bug')} fixed"),
        (mistaken, f"{count(mistaken, 'earlier finding')} withdrawn, not a bug"),
        (skipped, f"Skipped {count(skipped, 'file')}"),
        (excluded, f"Left out {count(excluded, 'file')} that `.garmrr.json` excludes"),
        (patches_only, "Saw only the patches, not the rest of the code"),
        (patchy, "The earlier review was incomplete. Comment `/garmrr full` to check everything again"),
        (not known, "GitHub could not say which earlier findings are still open"),
    ) if applies)]


def started(sha, shown):
    """The overview while a review runs: a notice, then what was shown before."""
    earlier = shown.rpartition(STARTED[1])[2].strip()
    result = "The result below is from an earlier review." if earlier else "The result will replace this comment."
    notice = "\n".join([STARTED[0], f"🐾 **Garmr started reviewing `{sha[:7]}`.** {result}", STARTED[1]])
    return "\n\n".join(filter(None, [notice, earlier]))


def overview(marker, verdict, findings, review, details, model=None, reviewed=0, known=True):
    """The one comment that is kept up to date: how it went, what the agent wrote, every open finding. The rest is folded.

    known is False when GitHub could not say which earlier findings are still open.
    """
    details = [*details, *([SETTLE, TREATS] if findings else [])]
    return "\n\n".join(filter(None, [
        f"{marker}\n## 🐾 {headline(verdict, findings, reviewed, known)}",
        review and "\n".join([ABOUT[0], review, ABOUT[1]]),
        findings and table(findings),
        fold(" ".join(filter(None, ("About this review", model and model_chip(model)))), "\n".join(f"- {n}" for n in details)),
    ]))
