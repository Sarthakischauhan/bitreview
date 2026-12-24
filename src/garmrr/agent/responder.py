"""Answer a developer's reply to a review comment."""

from garmrr.adapters import symphony
from garmrr.agent.prompts import ANSWER


async def answer(model, payload):
    record = await symphony.complete(model, ANSWER, payload, stage="answer")
    text = record["output_text"].strip()
    if not text:
        raise ValueError("Empty answer")
    return text[:1200]
