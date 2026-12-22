"""POST /jobs: the Cloudflare Queue delivers events here and keeps asking until one is done."""

import json
import os
import re
import time

from fastapi import APIRouter, Request, Response

from garmrr.adapters.github.auth import allowed
from garmrr.api.events import route, signed
from garmrr.services import hosted
from garmrr.services.pull_request import handle

router = APIRouter()


@router.post("/jobs")
async def deliver(request: Request):
    signature = request.headers.get("X-Garmrr-Signature", "")
    if not re.fullmatch(r"sha256=[0-9a-f]{64}", signature):
        return Response(status_code=401)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 8192:
            return Response(status_code=413)
        body.extend(chunk)
    if not signed(os.environ["QUEUE_SECRET"], body, signature):
        return Response(status_code=401)
    try:
        message = json.loads(body)
        delivery = message["delivery"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", delivery):
            return Response(status_code=400)
        if abs(time.time() - message["timestamp"]) > 300:
            return Response(status_code=401)
        job = route(message["event"], message["payload"])
    except (TypeError, KeyError, ValueError, AttributeError):
        return Response(status_code=400)
    state = "done"  # Nothing to do for this event or installation.
    if job and allowed(job[0]):
        state = await hosted.dispatch(request.app.state.active_jobs, job, message, handle)
    if state == "done":
        return Response(status_code=200, headers={"X-Garmrr-Done": delivery})
    if state == "failed":
        return Response(status_code=503)
    return Response(status_code=202, headers={"X-Garmrr-Pending": delivery})
