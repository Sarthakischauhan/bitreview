"""POST /webhook: GitHub calls this directly when there is no Cloudflare Worker in front."""

import asyncio
import json
import os

from fastapi import APIRouter, Request, Response

from garmrr.api.events import route, signed
from garmrr.repositories.jobs import enqueue

router = APIRouter()
LIMIT = 26_000_000  # GitHub caps payloads at 25 MB.


@router.post("/webhook")
async def receive(request: Request):
    if int(request.headers.get("content-length") or 0) > LIMIT:
        return Response(status_code=413)
    body = await request.body()
    if not signed(os.environ["WEBHOOK_SECRET"], body, request.headers.get("X-Hub-Signature-256")):
        return Response(status_code=401)
    try:
        job = route(request.headers.get("X-GitHub-Event"), json.loads(body))
    except (KeyError, ValueError, TypeError, AttributeError):
        return Response(status_code=400)
    if job:
        await asyncio.to_thread(enqueue, job, delivery=request.headers.get("X-GitHub-Delivery"))
        print(job[1], job[2], job[3], "queued", flush=True)
    return Response(status_code=202)
