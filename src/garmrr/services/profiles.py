"""The agent profiles for one review: garmrr's own, and the ones that the repository keeps in .agents/profiles."""

from garmrr.agent.profiles import BUNDLED
from garmrr.models.profile import NAME, parse

MOST = 20


def load(pull, sha):
    """Return the profiles by name, and a warning for each file that could not be used.

    sha is the base commit, so a pull request cannot change who reviews it. A file replaces garmrr's own of that name.
    """
    found, warnings, seen = {}, [], set()
    paths = pull.profile_paths(sha)
    for path in paths[:MOST]:
        name = path.stem
        try:
            if name in seen:
                raise ValueError("another file has the same name")
            seen.add(name)
            if (text := pull.text(sha, str(path))) is not None:
                found[name] = parse(name, text)
        except ValueError as error:
            warnings.append(f"Ignored the profile {f'`{name}`' if NAME.fullmatch(name) else 'with an odd name'}: {error}")
    if len(paths) > MOST:
        warnings.append(f"Ignored {len(paths) - MOST} of {len(paths)} profiles: only the first {MOST} by file name are read")
    return BUNDLED | found, warnings
