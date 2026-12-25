from importlib.resources import files


def load(name):
    return files(__package__).joinpath(name + ".md").read_text(encoding="utf-8").strip()


def skill(name):
    """The instructions of a bundled skill, without the header that describes it to people and tools."""
    text = files("garmrr.agent").joinpath("skills", name, "SKILL.md").read_text(encoding="utf-8")
    return text.split("---\n", 2)[2].strip()


REVIEW = load("review") + "\n\n# Writing the review\n\n" + skill("write-review")
SETTLE = "\n\n# Earlier findings\n\n" + skill("settle-findings")
HELPER = load("helper")
ANSWER = load("answer")
