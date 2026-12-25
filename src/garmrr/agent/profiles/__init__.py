from importlib.resources import files

from garmrr.models.profile import parse

LEAD = "reviewer"  # The profile that runs the review. It can ask the others for help.
BUNDLED = {name: parse(name, files(__package__).joinpath(name + ".yaml").read_text(encoding="utf-8"))
           for name in (LEAD, "scout", "skeptic")}
