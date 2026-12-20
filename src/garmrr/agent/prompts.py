from importlib.resources import files


def load(name):
    return files("garmrr.agent").joinpath("prompts", name + ".md").read_text(encoding="utf-8").strip()


POLICY = load("policy")
UNTRUSTED = load("untrusted")
PLAN = load("plan")
INVESTIGATE = load("investigate")
VERIFY = load("verify")
ANSWER = load("answer")
