"""Follow one Symphony session live: a log line and a Langfuse observation per model turn and tool call.

Observations are exported as they end, so a session that hangs or is killed still shows what it did.
"""

import sys
import time

from core_harness import Addon, HarnessLimitExceeded

from garmrr.adapters.tracing import annotate, start

ENDED = {"run_failed", "run_cancelled", "run_limit_exceeded"}
HIDDEN = {"provider_state", "tool_call_metadata"}


class RefusalLimit(Addon):
    """End a session that keeps making calls garmrr refuses. Accepted findings are kept."""

    name = "refusals"
    MAX = 5

    def __init__(self):
        self.count = 0

    async def on_tool(self, *, tool_call, result):
        refused = str(result.content).startswith("refused:")
        self.count = self.count + 1 if refused else 0
        if self.count >= self.MAX:
            raise HarnessLimitExceeded("refused_calls", self.count, self.MAX, "Too many refused calls in a row")


class SessionTrace(Addon):
    name = "trace"

    def __init__(self, model, effort=None):
        # Langfuse prices models by their bare name.
        self.model, self.effort = model.partition(":")[2] or model, effort
        self.id, self.messages, self.seen = "", [], 0
        self.turn, self.tools = None, {}
        self.reset()

    def reset(self):
        self.text, self.calls = "", {}
        self.usage = dict.fromkeys(("prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens"), 0)

    def attach(self, harness):
        self.id = (harness.session_id or "")[:8]
        harness.sink.subscribe(self.event)

    async def before_turn(self, *, messages, **_):
        self.messages = messages

    async def on_compact(self, **_):
        self.seen = 0  # The history was rewritten, so show the model's whole input again.

    def event(self, name, payload):
        if handler := getattr(self, "on_" + name, None):
            handler(payload)
        elif name in ENDED:
            self.abort(payload.get("limit") or payload.get("error_type") or name)

    def say(self, text):
        """Progress for the server log. Never include prompts, code or tool arguments."""
        print(f"session {self.id} {text}", file=sys.stderr, flush=True)

    def on_turn_started(self, payload):
        self.reset()
        self.started = time.monotonic()
        # Each turn repeats the whole conversation, so record only what is new to the model.
        new = [m.model_dump(mode="json", exclude_none=True, exclude=HIDDEN) for m in self.messages[self.seen:]]
        self.seen = len(self.messages) + 1  # Skip this turn's own reply, which is its output.
        self.turn = start("garmrr.turn", "generation", turn=payload["turn"], messages_in_context=len(self.messages))
        annotate(self.turn, input=new, model=self.model,
                 parameters={"reasoning_effort": self.effort} if self.effort else None)

    def on_text_delta(self, payload):
        self.text += payload["delta"]

    def on_tool_call_started(self, payload):
        self.calls[payload["tool_call_id"]] = {"name": payload["tool_name"], "arguments": ""}

    def on_tool_call_delta(self, payload):
        self.calls.setdefault(payload["tool_call_id"], {"arguments": ""})["arguments"] += payload["delta"]

    def on_tool_call_arguments(self, payload):
        self.calls.setdefault(payload["tool_call_id"], {})["arguments"] = payload["arguments"]

    def on_usage(self, payload):
        for name in self.usage:
            self.usage[name] += payload.get(name) or 0

    def on_model_retry_scheduled(self, payload):
        self.say(f"model retry {payload.get('attempt')}: {payload.get('reason')}")
        if payload.get("resets_stream"):
            self.reset()

    def on_response_interrupted(self, payload):
        annotate(self.turn, level="WARNING", message=payload["reason"])

    def on_turn_completed(self, payload):
        self.say(f"turn {payload['turn']} took {time.monotonic() - self.started:.1f}s, "
                 f"{self.usage['prompt_tokens']} tokens in, {self.usage['completion_tokens']} out, "
                 f"calls: {', '.join(c.get('name') or '?' for c in self.calls.values()) or 'none'}")
        self.end_turn()

    def end_turn(self, **outcome):
        if self.turn is None:
            return
        cached, written = self.usage["cache_read_tokens"], self.usage["cache_write_tokens"]
        usage = {"input": max(0, self.usage["prompt_tokens"] - cached - written),
                 "input_cached_tokens": cached, "input_cache_creation": written,
                 "output": self.usage["completion_tokens"]}
        annotate(self.turn, output={"text": self.text, "tool_calls": list(self.calls.values())},
                 usage={k: v for k, v in usage.items() if v}, **outcome)
        self.turn.end()
        self.turn = None

    def on_tool_execution_started(self, payload):
        tool = start(payload["tool_name"], "tool", tool_call_id=payload["tool_call_id"])
        annotate(tool, input=payload["arguments"])
        self.tools[payload["tool_call_id"]] = tool

    def on_tool_execution_completed(self, payload):
        status, result = payload["status"], payload["result"]
        # A refused report is a normal reply to the model, but many in a row mean it is stuck.
        refused = status == "success" and result.startswith("refused:")
        self.say(f"tool {payload['tool_name']} {'refused' if refused else status} in {payload['duration_ms']}ms")
        tool = self.tools.pop(payload["tool_call_id"], None)
        if status != "success":
            annotate(tool, level="ERROR", message=status)
        elif refused:
            annotate(tool, level="WARNING", message="refused")
        annotate(tool, output=result)
        if tool is not None:
            tool.end()

    def close(self):
        """End whatever Symphony left open, so every observation reaches Langfuse."""
        if self.turn or self.tools:
            self.abort("interrupted")

    def abort(self, reason):
        self.say(f"stopped: {reason}")
        self.end_turn(level="ERROR", message=reason)
        for tool in self.tools.values():
            if tool is not None:
                annotate(tool, level="ERROR", message=reason)
                tool.end()
        self.tools.clear()
