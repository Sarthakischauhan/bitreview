"""Opt-in OTLP export. Never export prompts, tool arguments, outputs or exception text."""

import logging
import os
from base64 import b64encode
from contextlib import contextmanager
from functools import lru_cache
from urllib.parse import urlsplit


@lru_cache
def tracer():
    public = os.getenv("LANGFUSE_PUBLIC_KEY")
    private = os.getenv("LANGFUSE_SECRET_KEY")
    if not (public and private):
        return None
    url = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").rstrip("/")
    if urlsplit(url).scheme != "https":
        raise ValueError("Use an HTTPS Langfuse endpoint")
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    header = b64encode(f"{public}:{private}".encode()).decode()
    exporter = OTLPSpanExporter(
        endpoint=url + "/api/public/otel/v1/traces", headers={"Authorization": "Basic " + header}, timeout=5
    )
    provider = TracerProvider(resource=Resource({"service.name": "garmrr"}))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider.get_tracer("garmrr")


@contextmanager
def span(name, **attributes):
    try:
        client = tracer()
    except Exception:
        logging.warning("Langfuse disabled: check tracing extra and configuration")
        client = None
    if client is None:
        yield None
    else:
        with client.start_as_current_span(
            name, attributes=attributes, record_exception=False, set_status_on_exception=False
        ) as current:
            try:
                yield current
            except BaseException:
                current.set_attribute("error", True)
                raise
