import hmac
import os
from functools import partial

from core_ai.registry import ModelRegistry
from core_server import RunManager, ServerConfig, create_app
from fastapi import Depends, HTTPException

from garmrr.adapters.symphony import StageCancelled, stage_runner, trace
from garmrr.adapters.tracing import span
from garmrr.agent import answer, review
from garmrr.api.runs import managed_stage
from garmrr.models.messages import AnswerRequest, AnswerResult, ReviewRequest, ReviewResult
from garmrr.settings import Settings, embedded, policy


async def reject_generic_runs(request, session_id):
    raise HTTPException(403, "Use the review or answer endpoint")


async def authorize(request, context):
    if embedded():  # Embedded stages live on private per-job loops.
        return False
    token = os.getenv("GARMRR_RUN_TOKEN")
    return bool(token) and hmac.compare_digest(
        request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()
    )


if Settings.load().backend == "sprites" and not embedded():
    # Services own the Sprite, so the agent must share their process to use it.
    raise RuntimeError("EXECUTION_BACKEND=sprites needs GARMRR_IN_PROCESS=true. Use docker with a separate agent")

runs = RunManager(**policy().server.model_dump())
# Agent sessions own their provider registries. Generic chat submissions are disabled.
config = ServerConfig(
    registry=ModelRegistry(),
    model_id=Settings.load().model,
    resolve_run_context=reject_generic_runs,
    authorize_run=authorize,
)
app = create_app(config, run_manager=runs)


async def managed():
    # A queue thread creates a new event loop per job. Never share asyncio locks across loops.
    local = RunManager(**policy().server.model_dump()) if embedded() else runs
    token = stage_runner.set(partial(managed_stage, local))
    try:
        yield
    finally:
        stage_runner.reset(token)
        if local is not runs:
            await local.shutdown()



def summary(record):
    return {
        "stage": record["stage"],
        "run_id": record.get("run_id"),
        "model": record.get("model"),
        "session": record.get("session_id"),
        "elapsed": record.get("elapsed"),
        "usage": record.get("usage", {}),
        "calls": len(record.get("tool_calls", [])),
    }


@app.post("/review", dependencies=[Depends(managed)], response_model=ReviewResult, response_model_exclude_none=True)
async def run(payload: ReviewRequest):
    data = payload.model_dump()
    records = []
    token = trace.set(records)
    try:
        with span("garmrr.review", review_id=payload.review_id):
            result = await review(Settings.load().model, data, data["files"])
            return dict(result, stages=[summary(r) for r in records])
    except StageCancelled:
        raise HTTPException(409, "Stage cancelled") from None
    except Exception:
        raise HTTPException(502, "Review failed") from None
    finally:
        trace.reset(token)


@app.post("/answer", dependencies=[Depends(managed)], response_model=AnswerResult)
async def reply(payload: AnswerRequest):
    try:
        return await answer(Settings.load().model, payload.model_dump())
    except StageCancelled:
        raise HTTPException(409, "Stage cancelled") from None
    except Exception:
        raise HTTPException(502, "Answer failed") from None
