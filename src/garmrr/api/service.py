import os

from fastapi import FastAPI, HTTPException

from garmrr.review.orchestrator import answer, review

app = FastAPI()


@app.post("/review")
async def run(payload: dict):
    try:
        return await review(
            os.getenv("REVIEW_MODEL", "openai:gpt-5.4-mini"), payload, payload["files"]
        )
    except Exception:
        raise HTTPException(502, "Review failed") from None


@app.post("/answer")
async def reply(payload: dict):
    try:
        return await answer(os.getenv("REVIEW_MODEL", "openai:gpt-5.4-mini"), payload)
    except Exception:
        raise HTTPException(502, "Answer failed") from None
