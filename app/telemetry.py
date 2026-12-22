"""Cloud Trace export and trace propagation, on when TRACING=true."""

from __future__ import annotations

import os


def setup(app, service: str) -> None:
    if os.environ.get("TRACING") != "true":
        return
    from opentelemetry import trace
    from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    # CPU is only allocated during requests, so spans are sent right away instead of in batches.
    provider.add_span_processor(SimpleSpanProcessor(CloudTraceSpanExporter()))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()
    FastAPIInstrumentor.instrument_app(app)
