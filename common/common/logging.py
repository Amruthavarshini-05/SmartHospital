"""Structured JSON logging (section 7.4).

Every line carries ts, level, service, event, trace_id and correlation_id.
Use `log_event("appointment.booked", patient_ref=..., duration_ms=...)`.
Never pass names, phone numbers, notes or lab values as fields.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

from opentelemetry import trace

from .context import correlation_id_var, user_role_var

_SERVICE = "unknown-service"
_STD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}

# Fields that must never appear in telemetry. The formatter drops them defensively.
_FORBIDDEN = {"name_full", "first_name", "last_name", "phone", "email", "address", "insurance_id",
              "note", "notes", "text", "prompt", "response", "value", "password", "token"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span().get_span_context()
        doc = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "level": record.levelname,
            "service": _SERVICE,
            "event": getattr(record, "event", None) or record.getMessage(),
            "trace_id": format(span.trace_id, "032x") if span.is_valid else None,
            "correlation_id": correlation_id_var.get() or None,
        }
        role = user_role_var.get()
        if role:
            doc["user_role"] = role
        for key, val in record.__dict__.items():
            if key in _STD_ATTRS or key in doc or key.startswith("_") or key == "event":
                continue
            if key in _FORBIDDEN:
                continue
            doc[key] = val
        if record.getMessage() and record.getMessage() != doc["event"]:
            doc["message"] = record.getMessage()
        if record.exc_info:
            doc["exception"] = self.formatException(record.exc_info)
        return json.dumps({k: v for k, v in doc.items() if v is not None}, default=str)


def setup_logging(service_name: str, level: str = "INFO") -> None:
    global _SERVICE
    _SERVICE = service_name
    root = logging.getLogger()
    root.setLevel(level.upper())
    for h in list(root.handlers):
        if isinstance(h, logging.StreamHandler) and getattr(h, "_sh_json", False):
            root.removeHandler(h)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._sh_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    for noisy in ("uvicorn.access", "azure", "aio_pika", "aiormq", "httpx", "httpcore", "sqlalchemy.engine"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


logger = logging.getLogger("smarthospital")


def log_event(event: str, level: int = logging.INFO, **fields) -> None:
    """Emit one structured log line. Extra fields become customDimensions in App Insights."""
    fields = {k: v for k, v in fields.items() if k not in _FORBIDDEN}
    logger.log(level, event, extra={"event": event, **fields})
