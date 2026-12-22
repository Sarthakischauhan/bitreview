import re
import unittest
from pathlib import Path

from garmrr.models.comment import heading
from garmrr.models.diagram import mermaid
from garmrr.services import presentation
from garmrr.services.commands import TRICKS, commands

BODY = "**Fails when `a|b` is empty**\n\nIt breaks.\n\nCheck it."
BUG = dict(path="a|b.py", line=3, side="RIGHT", severity="high", proven=True, tested=True, body=BODY)


class PresentationTests(unittest.TestCase):
    def test_chips_do_not_change_what_a_finding_is(self):
        posted = presentation.inline(BUG)
        self.assertEqual(set(posted), {"path", "line", "side", "body"})
        self.assertEqual(re.findall(r'alt="(.*?)"', posted["body"]), ["High severity", "Reproduced", "Fix tested"])
        self.assertEqual(heading(posted["body"]), heading(BODY))
        self.assertEqual(presentation.plain(posted["body"]), BODY)
        self.assertEqual(presentation.plain(None), "")

    def test_every_chip_has_an_image(self):
        folder = Path(__file__).parents[1] / "assets/chips"
        self.assertEqual({p.stem for p in folder.glob("*.svg")}, set(presentation.LABELS))

    def test_overview(self):
        def show(findings=(), reviewed=2, partial=False, diagrams=()):
            return presentation.overview("<!-- m -->", findings, ["Adds x."], diagrams, reviewed, partial, ["2 files sniffed"])

        text = show([BUG], diagrams=["flowchart LR"])
        self.assertTrue(text.startswith("<!-- m -->\n## 🐾 Garmr dug up 1 bug\n\nAdds x."))
        self.assertIn("```mermaid\nflowchart LR\n```", text)
        self.assertIn(r"| Fails when `a\|b` is empty | `a\|b.py:3` |", text)
        self.assertIn("found no bugs\n", show())
        self.assertIn("in the part it got to sniff", show(partial=True))
        self.assertIn("nothing to sniff", show(reviewed=0))
        self.assertNotIn("👍", show())

    def test_tricks_are_commands(self):
        def said(word):
            return commands([dict(id=5, body="/garmrr " + word, author_association="OWNER")])

        for trick, command in TRICKS.items():
            self.assertEqual(said(trick), said(command))
            self.assertIn(f"| `/garmrr {command}` | `/garmrr {trick}` |", presentation.HELP)

    def test_diagram_text_cannot_become_syntax(self):
        steps = [{"from": "end", "to": "A]; click n0 \"http://x\"", "label": "%%{init}%% <b>@me</b>", "changed": True}] * 2
        for kind in ("flow", "sequence"):
            self.assertNotRegex(mermaid(kind, steps).split("\n", 1)[1].replace("->>", "").replace("==>", ""), r"[%{}<>;@#]|://")
        self.assertIn("REDACTED", mermaid("flow", [dict(steps[0], label="password = 'correcthorse1'")] * 2))
        for bad in (None, [], steps * 7, [dict(steps[0], label="...")] * 2, [dict(steps[0], to=None)] * 2, ["x", "y"]):
            with self.assertRaises(ValueError):
                mermaid("flow", bad)


if __name__ == "__main__":
    unittest.main()
