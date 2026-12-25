import re
import unittest
from pathlib import Path

from garmrr.models import presentation
from garmrr.models.commands import TRICKS, commands
from garmrr.models.comment import heading, rank

BODY = "**Fails when `a|b` is empty**\n\nIt breaks.\n\nCheck it."
BUG = dict(path="a|b.py", line=3, side="RIGHT", severity="high", proven=True, tested=True, body=BODY)


class PresentationTests(unittest.TestCase):
    def test_chips_do_not_change_what_a_finding_is(self):
        posted = presentation.inline(BUG)
        self.assertEqual(set(posted), {"path", "line", "side", "body"})
        self.assertEqual(re.findall(r'alt="(.*?)"', posted["body"].split("\n\n")[1]), ["High", "Reproduced", "Fix tested"])
        self.assertEqual(heading(posted["body"]), heading(BODY))
        self.assertEqual(presentation.plain(posted["body"]), BODY)
        self.assertEqual(presentation.plain(None), "")
        self.assertEqual(presentation.plain("Says **High** · here"), "Says **High** · here")

    def test_every_chip_has_its_image(self):
        folder = Path(__file__).parents[1] / "assets/chips"
        self.assertEqual({p.stem for p in folder.iterdir()}, set(presentation.LABELS))

    def test_findings_from_before_the_chips_still_count(self):
        old = ("**Slow**\n\n**Medium** · 🎾 Reproduced\n\nIt waits.\n\n"
               '<sub>Sniffed out by <img src="https://models.dev/logos/openai.svg"> gpt-5.4-mini</sub>')
        self.assertEqual(presentation.posted("a.py", 1, old), dict(
            path="a.py", line=1, body="**Slow**\n\nIt waits.", severity="medium", proven=True, tested=False))

    def test_a_finding_names_its_model_without_changing_what_it_is(self):
        for model, maker, dark, name in (
            ("openai:gpt-5.4-mini", "openai", "openai", "gpt-5.4-mini"),
            ("gemini:gemini-3.8-flash", "google", "google-gemini", "gemini-3.8-flash"),
            ("vercel:openai/gpt-5.4-mini", "openai", "openai", "gpt-5.4-mini via vercel"),
            ("openrouter:deepseek/new-model", "deepseek", None, "new-model via openrouter"),
            ("ollama:qwen<3>", "ollama", None, "qwen&lt;3&gt;"),
        ):
            with self.subTest(model):
                body = presentation.inline(dict(BUG, model=model))["body"]
                self.assertTrue(body.split("\n\n")[1].endswith(name + "</kbd>"))
                self.assertIn(f'src="https://models.dev/logos/{maker}.svg"', body)
                self.assertEqual(f"https://github.com/{dark}.png" in body, dark is not None)
                self.assertEqual(presentation.plain(body), BODY)
                self.assertEqual(presentation.posted("a|b.py", 3, body), {k: v for k, v in BUG.items() if k != "side"})

    def test_overview(self):
        def show(verdict, findings=(), **more):
            return presentation.overview("<!-- m -->", verdict, findings, "Adds x.\n\n| a |", ["2 files"], **dict(dict(reviewed=2), **more))

        text = show("block", [BUG], model="openai:m1")
        self.assertTrue(text.startswith("<!-- m -->\n## 🐾 1 open bug to fix before merging\n\n<!-- garmrr-about -->\nAdds x."))
        self.assertEqual(presentation.about(text), "Adds x.\n\n| a |")
        self.assertIsNone(presentation.about("<!-- garmrr:abc:0 -->\n## Older layout"))
        self.assertIn(r"| Fails when `a\|b` is empty | `a\|b.py:3` |", text)
        self.assertNotIn("Reproduced", text)
        shown, folded = text.split("<details>")
        for detail in ("2 files", "To settle one", "👍", "m1</kbd></summary>"):
            self.assertNotIn(detail, shown)
            self.assertIn(detail, folded)
        self.assertNotIn("👍", show("safe"))
        for verdict, findings, more, line in (
            ("safe", [], {}, "All clear, safe to merge"), ("call", [BUG, BUG], {}, "2 open bugs, your call"),
            ("unsure", [], {}, "No bugs found, but some of this went unchecked"),
            ("unsure", [], dict(known=False), "No new bugs found, but some of this went unchecked"),
            ("unsure", [BUG], {}, "1 open bug, but some of this went unchecked"),
            ("unsure", [], dict(reviewed=0), "Nothing to sniff here"),
        ):
            self.assertIn(f"## 🐾 {line}\n", show(verdict, findings, **more))

    def test_a_finding_reads_back_as_it_was_posted(self):
        body = presentation.inline(BUG)["body"]
        self.assertEqual(presentation.posted("a|b.py", 3, body), {k: v for k, v in BUG.items() if k != "side"})

    def test_tricks_are_commands(self):
        def said(word):
            return commands([dict(id=5, body="/garmrr " + word, author_association="OWNER")])

        for trick, command in TRICKS.items():
            self.assertEqual(said(trick), said(command))
            self.assertIn(f"| `/garmrr {command}` | `/garmrr {trick}` |", presentation.HELP)

    def test_structured_severity_wins(self):
        medium = dict(severity="medium", body="**High** retry count", proven=True)
        high = dict(severity="high", body="Lost payment")
        self.assertEqual(rank([medium, high]), [high, medium])


if __name__ == "__main__":
    unittest.main()
