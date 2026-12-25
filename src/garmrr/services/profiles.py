"""The agent profiles for one review: garmrr's own, and the ones that the repository keeps in .agents/profiles."""

from garmrr.agent.profiles import BUNDLED
from garmrr.models.profile import NAME, parse


def load(pull, sha):
    """Return the profiles by name, and a warning for each file that could not be used.

    sha is the base commit, so a pull request cannot change who reviews it. A file replaces garmrr's own of that name.
    """
    found, warnings = {}, []
    for name, text in pull.profiles(sha).items():
        try:
            found[name] = parse(name, text)
        except ValueError as error:
            warnings.append(f"Ignored the profile {f'`{name}`' if NAME.fullmatch(name) else 'with an odd name'}: {error}")
    return BUNDLED | found, warnings
