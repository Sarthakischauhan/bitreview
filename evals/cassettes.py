"""Record model sessions once, then replay them offline."""

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

from garmrr.adapters import symphony


class Cassettes:
    def __init__(self, folder, replay):
        self.folder, self.replay = Path(folder), replay

    def path(self, request):
        """Any change to the prompt, model, input or tools needs a new recording."""
        text = json.dumps(dict(request, tools=sorted(request["tools"])), ensure_ascii=False, sort_keys=True)
        return self.folder / f"{request['stage']}-{hashlib.sha256(text.encode()).hexdigest()[:24]}.json"

    async def __call__(self, request, run):
        path = self.path(request)
        if self.replay:
            return json.loads(path.read_text())
        record = await run()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
        return record


@contextmanager
def cassettes(folder, mode):
    """mode is live, record or replay."""
    token = symphony.interceptor.set(None if mode == "live" else Cassettes(folder, mode == "replay"))
    try:
        yield
    finally:
        symphony.interceptor.reset(token)
