"""Error taxonomy (section 7.9) and the consistent error response format (section 4.4)."""
from __future__ import annotations

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace

from .context import get_correlation_id
from .logging import log_event

RETRYABLE = {"DEP_TIMEOUT", "DEP_UNAVAILABLE", "EVENT_PUBLISH_FAILED", "LLM_RATE_LIMIT", "LLM_TIMEOUT"}


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details or {}


def not_found(what: str) -> AppError:
    return AppError("NOT_FOUND", f"{what} not found", 404)


def conflict(message: str, **details) -> AppError:
    return AppError("DB_CONFLICT", message, 409, details)


def forbidden(message: str = "You do not have permission for this action") -> AppError:
    return AppError("AUTH_FORBIDDEN", message, 403)


def _body(code: str, message: str, details: dict | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {},
                      "correlation_id": get_correlation_id()}}


def install_error_handlers(app) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        span = trace.get_current_span()
        span.set_attribute("error.code", exc.code)
        if exc.status >= 500:
            span.record_exception(exc)
        log_event("request.error", error_code=exc.code, status=exc.status,
                  operation=f"{request.method} {request.url.path}")
        return JSONResponse(_body(exc.code, exc.message, exc.details), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = [".".join(str(p) for p in e.get("loc", [])) for e in exc.errors()]
        return JSONResponse(_body("VALIDATION_ERROR", "Invalid input", {"fields": fields}), status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        span = trace.get_current_span()
        span.record_exception(exc)
        span.set_attribute("error.code", "INTERNAL_ERROR")
        import logging
        log_event("request.unhandled_exception", level=logging.ERROR, error_code="INTERNAL_ERROR",
                  exception_type=type(exc).__name__, operation=f"{request.method} {request.url.path}")
        return JSONResponse(_body("INTERNAL_ERROR", "Unexpected error"), status_code=500)
