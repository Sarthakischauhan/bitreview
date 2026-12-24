"""Opt-in OTLP export to Langfuse.

Prompts, code, tool arguments and outputs are exported only with LANGFUSE_CAPTURE_CONTENT=true, and
credentials are masked first. Exception text is never exported.
"""

import json
import logging
import os
from base64 import b64encode
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from urllib.parse import urlsplit

from garmrr.models.text import redact

CONTENT_CHARS = 200_000
# Langfuse groups observations by session only when every one of them carries the ID.
session_id = ContextVar("session_id", default=None)


def connection():
    """The Langfuse exporter, or None when no keys are set."""
    public = os.getenv("LANGFUSE_PUBLIC_KEY")
    private = os.getenv("LANGFUSE_SECRET_KEY")
    if not (public and private):
        return None
    url = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").rstrip("/")
    if urlsplit(url).scheme != "https":
        raise ValueError("Use an HTTPS Langfuse endpoint")
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    project_id = os.getenv("LANGFUSE_PROJECT_ID")
    if project_id:
        headers = {"Authorization": "Bearer " + private, "langfuse-project-id": project_id,
                   "x-langfuse-ingestion-version": "4"}
    else:
        header = b64encode(f"{public}:{private}".encode()).decode()
        headers = {"Authorization": "Basic " + header}
    return OTLPSpanExporter(
        endpoint=url + "/api/public/otel/v1/traces", headers=headers, timeout=5
    )


@lru_cache
def tracer():
    exporter = connection()
    if exporter is None:
        return None
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource({"service.name": "garmrr"}))
    provider.add_span_processor(BatchSpanProcessor(exporter, max_export_batch_size=32))
    return provider.get_tracer("garmrr")


def check():
    """Send one empty trace and wait for the answer. Normal exports fail quietly in the background."""
    exporter = connection()
    if exporter is None:
        return False
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SpanExportResult

    span = TracerProvider().get_tracer("garmrr").start_span("garmrr.check")
    span.end()
    return exporter.export([span]) is SpanExportResult.SUCCESS


def captures():
    return os.getenv("LANGFUSE_CAPTURE_CONTENT") == "true"


def clean(value):
    """Mask credentials before encoding, because JSON escapes would hide some of them."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def encode(value):
    value = clean(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > CONTENT_CHARS:
        text = text[:CONTENT_CHARS] + f"\n[truncated from {len(text)} characters]"
    return text


def annotate(observation, *, input=None, output=None, level=None, message=None, model=None, parameters=None, usage=None):
    """Add Langfuse fields. message must be a fixed label or a type name, never free text."""
    if observation is None:
        return
    fields = {"level": level, "status_message": message, "model.name": model,
              "model.parameters": json.dumps(parameters) if parameters else None,
              "usage_details": json.dumps(usage) if usage else None}
    if captures():
        fields.update({name: encode(value) for name, value in (("input", input), ("output", output)) if value is not None})
    for name, value in fields.items():
        if value is not None:
            observation.set_attribute("langfuse.observation." + name, value)


def labels(kind, attributes):
    result = {"langfuse.observation.type": kind, **attributes}
    if session := session_id.get():
        result["langfuse.session.id"] = session
    return result


def start(name, kind, **attributes):
    """Start a child of the current span. The caller ends it. Returns None when tracing is off."""
    try:
        client = tracer()
    except Exception:
        return None  # span() has already warned.
    return client and client.start_span(name, attributes=labels(kind, attributes))


@contextmanager
def span(name, kind="span", session=None, **attributes):
    """session groups traces. It names the pull request, so it counts as content."""
    try:
        client = tracer()
    except Exception:
        logging.warning("Langfuse disabled: check tracing extra and configuration")
        client = None
    if client is None:
        yield None
        return
    token = session_id.set(session if session and captures() else session_id.get())
    try:
        with client.start_as_current_span(
            name, attributes=labels(kind, attributes), record_exception=False, set_status_on_exception=False
        ) as current:
            try:
                yield current
            except BaseException as exc:
                current.set_attribute("error", True)
                annotate(current, level="ERROR", message=type(exc).__name__)
                raise
    finally:
        session_id.reset(token)
