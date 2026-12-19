import os

from fastapi import FastAPI, HTTPException

from reviewer import review

app = FastAPI()


@app.post("/review")
async def run(payload: dict):
    try:
        return await review(
            os.getenv("REVIEW_MODEL", "openai:gpt-5.4-mini"), payload, payload["files"]
        )
    except Exception:
        raise HTTPException(502, "Review failed") from None
