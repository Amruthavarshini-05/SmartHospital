"""OpenTelemetry set-up (Phase 11).

* On Azure: APPLICATIONINSIGHTS_CONNECTION_STRING is set -> Azure Monitor
  distro exports traces, metrics and logs to Application Insights. The
  service name becomes the cloud role name (application map node).
* Locally: OTEL_EXPORTER_OTLP_ENDPOINT points at the OpenTelemetry
  collector, which forwards traces to Jaeger and metrics to Prometheus.
* Neither set (unit tests): telemetry is a no-op.
"""
from __future__ import annotations

import logging
import os

from opentelemetry import metrics, trace
from opentelemetry.propagate import extract, inject

from .config import get_settings

_configured = False
tracer = trace.get_tracer("smarthospital")
meter = metrics.get_meter("smarthospital")


def setup_telemetry(service_name: str) -> None:
    global _configured
    if _configured:
        return
    _configured = True
    s = get_settings()
    os.environ.setdefault("OTEL_SERVICE_NAME", service_name)
    os.environ.setdefault("OTEL_RESOURCE_ATTRIBUTES", f"service.namespace=smart-hospital,deployment.environment={s.ENVIRONMENT}")

    if s.APPLICATIONINSIGHTS_CONNECTION_STRING:
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor(
            connection_string=s.APPLICATIONINSIGHTS_CONNECTION_STRING,
            logger_name="smarthospital",
            instrumentation_options={"fastapi": {"enabled": False}},  # instrumented per app below
            enable_live_metrics=True,
        )
    elif s.OTEL_EXPORTER_OTLP_ENDPOINT:
        from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create({"service.name": service_name, "service.namespace": "smart-hospital"})
        tp = TracerProvider(resource=resource)
        tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=s.OTEL_EXPORTER_OTLP_ENDPOINT, insecure=True)))
        trace.set_tracer_provider(tp)
        reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=s.OTEL_EXPORTER_OTLP_ENDPOINT, insecure=True),
                                               export_interval_millis=10000)
        metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))
    else:
        return

    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor().instrument()
    except Exception:  # pragma: no cover
        logging.getLogger(__name__).warning("httpx instrumentation unavailable")


def instrument_app(app, engine=None) -> None:
    s = get_settings()
    if not (s.APPLICATIONINSIGHTS_CONNECTION_STRING or s.OTEL_EXPORTER_OTLP_ENDPOINT):
        return
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,ready,metrics")
    if engine is not None:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

        # db.query spans carry the statement type and duration, never parameter values.
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, enable_commenter=False)


def current_traceparent() -> str | None:
    carrier: dict[str, str] = {}
    inject(carrier)
    return carrier.get("traceparent")


def context_from_traceparent(traceparent: str | None):
    if not traceparent:
        return None
    return extract({"traceparent": traceparent})
