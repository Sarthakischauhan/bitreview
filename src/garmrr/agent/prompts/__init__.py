from importlib.resources import files


def load(name):
    return files(__package__).joinpath(name + ".md").read_text(encoding="utf-8").strip()


REVIEW = load("review")
ANSWER = load("answer")
