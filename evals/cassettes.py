"""Record model sessions once, then replay them offline."""

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

from garmrr.adapters import symphony


class Cassettes:
    """mode is live, record or replay. Every session that ran is kept in records."""

    def __init__(self, folder, mode):
        self.folder, self.mode, self.records = Path(folder or "."), mode, []

    def path(self, request):
        """Any change to the prompt, model, input or tools needs a new recording."""
        text = json.dumps(dict(request, tools=sorted(request["tools"])), ensure_ascii=False, sort_keys=True)
        return self.folder / f"{request['stage']}-{hashlib.sha256(text.encode()).hexdigest()[:24]}.json"

    async def __call__(self, request, run):
        path = self.path(request)
        record = json.loads(path.read_text()) if self.mode == "replay" else await run()
        if self.mode == "record":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
        self.records.append(dict(record, stage=request["stage"]))
        return record


@contextmanager
def cassettes(folder=None, mode="live"):
    tape = Cassettes(folder, mode)
    token = symphony.interceptor.set(tape)
    try:
        yield tape
    finally:
        symphony.interceptor.reset(token)
