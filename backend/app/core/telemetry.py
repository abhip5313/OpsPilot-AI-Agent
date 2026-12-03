"""OpenTelemetry tracing for OpsPilot itself (opt-in: OTEL_ENABLED=true).

Traces the API requests OpsPilot receives, the outgoing httpx calls to Prometheus,
Loki and GitHub, and the evidence collection (one span per source). Nothing is
exported unless tracing is switched on, and /health is never traced.

Privacy: query strings of URLs are removed from spans before export, because they
can hold LogQL text or search words typed by a user. Authorization headers are never
recorded by these instrumentations.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Status, StatusCode

from app.core.config import Settings

EXCLUDED_URLS = "/health"
_URL_KEYS = ("http.url", "url.full", "http.target")
REDACTED = "[REDACTED]"

# The provider of the running application (None when tracing is off).
_active_provider: TracerProvider | None = None


def strip_query(url: str) -> str:
    """Remove the query string of a URL."""
    return url.split("?", 1)[0]


def _scrubbed(span: ReadableSpan) -> ReadableSpan:
    """Return the span without URL query strings (the same span when there is nothing to remove)."""
    attributes = dict(span.attributes or {})
    changed = False
    for key in _URL_KEYS:
        value = attributes.get(key)
        if isinstance(value, str) and "?" in value:
            attributes[key] = strip_query(value)
            changed = True
    if "url.query" in attributes:
        attributes["url.query"] = REDACTED
        changed = True
    if not changed:
        return span
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=attributes,
        events=span.events,
        links=span.links,
        kind=span.kind,
        status=span.status,
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class _ScrubbingProcessor(SpanProcessor):
    """Removes URL query strings from finished spans before they reach the exporter.

    Instrumentations add the URL after a span has started, so the cleaning happens
    when the span ends (a finished span cannot be changed, so a cleaned copy is passed on).
    """

    def __init__(self, inner: SpanProcessor) -> None:
        self._inner = inner

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        self._inner.on_start(span, parent_context)

    def on_end(self, span: ReadableSpan) -> None:
        self._inner.on_end(_scrubbed(span))

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


class Telemetry:
    """Handle of the running tracing setup. shutdown() flushes and switches everything off."""

    def __init__(self, provider: TracerProvider, app: FastAPI) -> None:
        self._provider = provider
        self._app = app
        self._closed = False

    @property
    def provider(self) -> TracerProvider:
        return self._provider

    def shutdown(self) -> None:
        global _active_provider
        if self._closed:
            return
        self._closed = True
        if _active_provider is self._provider:
            _active_provider = None
        FastAPIInstrumentor.uninstrument_app(self._app)
        HTTPXClientInstrumentor().uninstrument()
        self._provider.shutdown()


def setup_telemetry(app: FastAPI, settings: Settings, exporter: SpanExporter | None = None) -> Telemetry | None:
    """Switch tracing on for this app. Returns None when OTEL_ENABLED is false.

    exporter is for tests (spans are then handled synchronously); by default spans
    are sent in batches to the OTLP/HTTP endpoint (for example Jaeger).
    """
    global _active_provider
    if not settings.otel_enabled:
        return None

    resource = Resource.create(
        {"service.name": settings.otel_service_name, "deployment.environment": settings.app_env}
    )
    provider = TracerProvider(resource=resource, sampler=ParentBased(TraceIdRatioBased(settings.otel_sample_ratio)))
    if exporter is not None:
        inner: SpanProcessor = SimpleSpanProcessor(exporter)
    else:
        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces"
        inner = BatchSpanProcessor(
            OTLPSpanExporter(endpoint=endpoint, timeout=int(settings.otel_export_timeout_seconds))
        )
    provider.add_span_processor(_ScrubbingProcessor(inner))

    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, excluded_urls=EXCLUDED_URLS)
    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    _active_provider = provider
    return Telemetry(provider, app)


def get_tracer(name: str = "opspilot") -> trace.Tracer:
    """Tracer of the running application, or a no-op tracer when tracing is off."""
    if _active_provider is not None:
        return _active_provider.get_tracer(name)
    return trace.get_tracer(name)


@contextmanager
def traced(name: str, **attributes: str | int | bool) -> Iterator[trace.Span]:
    """Open a span around a block of work. An exception that leaves the block marks the span as failed."""
    with get_tracer().start_as_current_span(name, attributes=attributes or None) as span:
        yield span


def mark_failed(span: trace.Span, description: str) -> None:
    """Mark a span as failed for an error that was handled (not raised)."""
    span.set_status(Status(StatusCode.ERROR, description))