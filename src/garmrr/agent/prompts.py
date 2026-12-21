from importlib.resources import files


def load(name):
    return files("garmrr.agent").joinpath("prompts", name + ".md").read_text(encoding="utf-8").strip()


INLINE = load("inline")
POLICY = load("policy") + "\n" + INLINE
UNTRUSTED = load("untrusted")
PLAN = load("plan")
INVESTIGATE = load("investigate") + "\n" + INLINE
VERIFY = load("verify")
ANSWER = load("answer")
