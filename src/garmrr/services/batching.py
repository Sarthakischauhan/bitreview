"""Split changed files into batches and collect the rules for each."""

from fnmatch import fnmatchcase

from garmrr.settings import policy


def batch_rules(config, batch):
    names = [file["filename"] for file in batch]
    return config.get("rules", []) + [
        rule
        for scoped in config.get("path_rules", [])
        if any(fnmatchcase(name, scoped["path"]) for name in names)
        for rule in scoped["rules"]
    ]


def select(files, config):
    config_policy = policy()
    budget = config_policy.worker
    batches = []
    size = 0
    skipped = 0
    excluded = 0
    for file in files:
        if any(fnmatchcase(file["filename"], p) for p in config.get("exclude", [])):
            excluded += 1
            continue
        patch = file.get("patch")
        if not patch or (config_policy.request_chars and len(patch) > config_policy.request_chars):
            skipped += 1
            continue
        if not batches or (budget.patch_chars and size + len(patch) > budget.patch_chars):
            if len(batches) == budget.batches:
                skipped += 1
                continue
            batches.append([])
            size = 0
        batches[-1].append({"filename": file["filename"], "patch": patch})
        size += len(patch)
    return batches, skipped, excluded
