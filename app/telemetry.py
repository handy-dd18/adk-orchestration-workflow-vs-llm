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
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON, DEFAULT_ON

    provider = TracerProvider(
        resource=Resource.create({"service.name": service}),
        # Cloud Run marks most incoming requests as "not sampled", and the default follows that.
        # TRACE_ALL records every request, but each span is sent while the service waits.
        sampler=ALWAYS_ON if os.environ.get("TRACE_ALL") == "true" else DEFAULT_ON,
    )
    # CPU is only allocated during requests, so spans are sent right away instead of in batches.
    provider.add_span_processor(SimpleSpanProcessor(CloudTraceSpanExporter()))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()
    FastAPIInstrumentor.instrument_app(app)


def tag_run(run_id: str) -> str:
    """Put the run ID on the current span and return the trace ID, so logs can point to it."""
    from opentelemetry import trace

    span = trace.get_current_span()
    span.set_attribute("run_id", run_id)
    return f"{span.get_span_context().trace_id:032x}"
