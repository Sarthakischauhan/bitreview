from fastapi import FastAPI, HTTPException

from garmrr.agent.session import trace
from garmrr.observability.tracing import span
from garmrr.review.models import AnswerRequest, AnswerResult, ReviewRequest, ReviewResult
from garmrr.review.orchestrator import answer, review
from garmrr.settings import Settings

app = FastAPI()


def summary(record):
    return {
        "stage": record["stage"],
        "model": record.get("model"),
        "session": record.get("session_id"),
        "elapsed": record.get("elapsed"),
        "usage": record.get("usage", {}),
        "calls": len(record.get("tool_calls", [])),
    }


@app.post("/review", response_model=ReviewResult, response_model_exclude_none=True)
async def run(payload: ReviewRequest):
    data = payload.model_dump()
    records = []
    token = trace.set(records)
    try:
        with span("garmrr.review", review_id=payload.review_id):
            result = await review(Settings.load().model, data, data["files"])
            return dict(result, stages=[summary(r) for r in records])
    except Exception:
        raise HTTPException(502, "Review failed") from None
    finally:
        trace.reset(token)


@app.post("/answer", response_model=AnswerResult)
async def reply(payload: AnswerRequest):
    try:
        return await answer(Settings.load().model, payload.model_dump())
    except Exception:
        raise HTTPException(502, "Answer failed") from None
