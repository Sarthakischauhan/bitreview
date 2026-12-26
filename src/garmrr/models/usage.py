"""How much of what a model read came from its prompt cache."""


def input_use(*usages):
    """Input tokens of these sessions, how many were cached, and the share. Empty if no input was counted."""
    read, cached = (sum(usage.get(name) or 0 for usage in usages) for name in ("prompt_tokens", "cache_read_tokens"))
    return dict(input_tokens=read, cached_input_tokens=cached, cache_hit_rate=round(cached / read, 3)) if read else {}
