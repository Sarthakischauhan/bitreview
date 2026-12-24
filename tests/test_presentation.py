import unittest

from garmrr.models import presentation
from garmrr.models.commands import TRICKS, commands
from garmrr.models.comment import heading, rank

BODY = "**Fails when `a|b` is empty**\n\nIt breaks.\n\nCheck it."
BUG = dict(path="a|b.py", line=3, side="RIGHT", severity="high", proven=True, tested=True, body=BODY)


class PresentationTests(unittest.TestCase):
    def test_tags_do_not_change_what_a_finding_is(self):
        posted = presentation.inline(BUG)
        self.assertEqual(set(posted), {"path", "line", "side", "body"})
        self.assertEqual(posted["body"].split("\n\n")[1], "**High** · 🎾 Reproduced · 🦴 Fix tested")
        self.assertEqual(heading(posted["body"]), heading(BODY))
        self.assertEqual(presentation.plain(posted["body"]), BODY)
        self.assertEqual(presentation.plain(None), "")
        self.assertEqual(presentation.plain("Says **High** · here"), "Says **High** · here")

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
                self.assertTrue(body.endswith(name + "</sub>"))
                self.assertIn(f'src="https://models.dev/logos/{maker}.svg"', body)
                self.assertEqual(f"https://github.com/{dark}.png" in body, dark is not None)
                self.assertEqual(presentation.plain(body), BODY)
                self.assertEqual(presentation.posted("a|b.py", 3, body), {k: v for k, v in BUG.items() if k != "side"})

    def test_overview(self):
        def show(findings=(), reviewed=2, partial=False, explanation=None, known=True):
            return presentation.overview("<!-- m -->", findings, "Adds x.", explanation, reviewed, partial, ["2 files sniffed"], known=known)

        text = show([BUG], explanation="| Before | After |\n\n**Check first**")
        self.assertTrue(text.startswith("<!-- m -->\n## 🐾 Garmr dug up 1 open bug\n\n<!-- garmrr-about -->\nAdds x."))
        self.assertEqual(presentation.about(text), ("Adds x.", "| Before | After |\n\n**Check first**"))
        self.assertEqual(presentation.about(show()), ("Adds x.", None))
        self.assertEqual(presentation.about("<!-- garmrr:abc:0 -->\n## Older layout"), (None, None))
        self.assertIn("| **High**<br>🎾&nbsp;Reproduced<br>🦴&nbsp;Fix&nbsp;tested |", text)
        self.assertIn(r"| Fails when `a\|b` is empty | `a\|b.py:3` |", text)
        self.assertIn("found no bugs\n", show())
        self.assertIn("found no new bugs\n", show(known=False))
        self.assertIn("in the part it got to sniff", show(partial=True))
        self.assertIn("nothing to sniff", show(reviewed=0))
        self.assertNotIn("👍", show())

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
