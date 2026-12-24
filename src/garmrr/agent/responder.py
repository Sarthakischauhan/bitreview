"""Answer a developer's reply to a review comment."""


from garmrr.adapters import symphony
from garmrr.agent.prompts import ANSWER


async def answer(model, payload):
    data = {k: payload.get(k) for k in ("title", "path", "diff_hunk", "current_code", "question")}
    data["thread"] = payload.get("thread", [])[:8]
    record = await symphony.complete(model, ANSWER, data, stage="answer")
    text = record["output_text"]
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty answer")
    return {"answer": text.strip()[:1200]}
