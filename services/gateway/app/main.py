"""Edge gateway: the only public entry point (section 3.1, Phase 4).

* serves the web UI and proxies /api/v1/<resource>/... to the owning service
* validates the JWT (signature, expiry, issuer, audience) before forwarding
* per-client rate limiting and request-size limits
* adds the correlation id and starts the gateway.request span

On Azure, API Management can sit in front of this container (infra/apim.ps1)
and apply the same JWT and throttling policies at the edge.
"""
from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from common.auth import decode_token
from common import metrics
from common.config import get_settings
from common.context import correlation_id_var, new_correlation_id
from common.logging import log_event, setup_logging
from common.telemetry import instrument_app, setup_telemetry, tracer

SERVICE = "api-gateway"
s = get_settings()
setup_logging(SERVICE, s.LOG_LEVEL)
setup_telemetry(SERVICE)

ROUTES = {
    "auth": s.IDENTITY_URL, "users": s.IDENTITY_URL, "roles": s.IDENTITY_URL, "audit": s.IDENTITY_URL,
    "patients": s.PATIENT_URL,
    "departments": s.DOCTOR_URL, "doctors": s.DOCTOR_URL, "slots": s.DOCTOR_URL,
    "appointments": s.APPOINTMENT_URL, "waitlist": s.APPOINTMENT_URL,
    "encounters": s.EMR_URL, "prescriptions": s.EMR_URL, "emr": s.EMR_URL,
    "lab": s.LAB_URL,
    "pharmacy": s.PHARMACY_URL,
    "charges": s.BILLING_URL, "invoices": s.BILLING_URL, "payments": s.BILLING_URL, "claims": s.BILLING_URL,
    "billing": s.BILLING_URL,
    "wards": s.BED_URL, "beds": s.BED_URL, "admissions": s.BED_URL, "occupancy": s.BED_URL,
    "notifications": s.NOTIFICATION_URL,
    "chat": s.ORCHESTRATOR_URL, "approvals": s.ORCHESTRATOR_URL, "agents": s.ORCHESTRATOR_URL,
    "chains": s.ORCHESTRATOR_URL, "ops": s.ORCHESTRATOR_URL, "memory": s.ORCHESTRATOR_URL,
}
SERVICES = {"identity": s.IDENTITY_URL, "patient": s.PATIENT_URL, "doctor": s.DOCTOR_URL, "appointment": s.APPOINTMENT_URL,
            "emr": s.EMR_URL, "lab": s.LAB_URL, "pharmacy": s.PHARMACY_URL, "billing": s.BILLING_URL, "bed": s.BED_URL,
            "notification": s.NOTIFICATION_URL, "orchestrator": s.ORCHESTRATOR_URL, "agents": s.AGENTS_URL, "mcp": s.MCP_URL}
PUBLIC = {("POST", "/v1/auth/login"), ("GET", "/v1/auth/jwks"), ("GET", "/v1/auth/openid-configuration"), ("GET", "/v1/roles")}
MAX_BODY = int(os.environ.get("GATEWAY_MAX_BODY_BYTES", 1_000_000))
RATE_PER_MIN = int(os.environ.get("GATEWAY_RATE_PER_MIN", 300))
LOGIN_RATE_PER_MIN = int(os.environ.get("GATEWAY_LOGIN_RATE_PER_MIN", 30))
STATIC_DIR = os.environ.get("STATIC_DIR", "/app/static")
HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "upgrade"}

app = FastAPI(title="Smart Hospital API Gateway", version="1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
instrument_app(app)
client = httpx.AsyncClient(timeout=float(os.environ.get("GATEWAY_UPSTREAM_TIMEOUT", 60)))
_buckets: dict[str, list[float]] = defaultdict(list)


def _rate_limited(key: str, limit: int) -> bool:
    now = time.monotonic()
    window = [t for t in _buckets[key] if now - t < 60]
    window.append(now)
    _buckets[key] = window
    return len(window) > limit


def _err(code: str, msg: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": msg, "correlation_id": correlation_id_var.get()}}, status_code=status)


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE}


@app.get("/ready")
async def ready():
    return {"status": "ready"}


@app.get("/api/platform/health")
async def platform_health():
    """Aggregated readiness of every service (used by the SRE view and availability tests)."""

    async def check(name, url):
        t = time.perf_counter()
        try:
            r = await client.get(url + "/ready", timeout=3)
            return name, {"status": "up" if r.status_code == 200 else "degraded", "ms": round((time.perf_counter() - t) * 1000),
                          "checks": r.json().get("checks") if r.headers.get("content-type", "").startswith("application/json") else None}
        except Exception:  # noqa: BLE001
            return name, {"status": "down", "ms": None}

    results = dict(await asyncio.gather(*(check(n, u) for n, u in SERVICES.items())))
    overall = "up" if all(v["status"] == "up" for v in results.values()) else "degraded"
    return {"status": overall, "services": results}


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy(path: str, request: Request):
    cid = request.headers.get("x-correlation-id") or new_correlation_id()
    correlation_id_var.set(cid)
    client_ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "unknown").split(",")[0]
    upstream_path = "/" + path
    method = request.method
    start = time.perf_counter()

    with tracer.start_as_current_span("gateway.request") as span:
        span.set_attribute("route", upstream_path.split("?")[0][:80])
        is_login = upstream_path == "/v1/auth/login"
        if _rate_limited(f"{client_ip}:{'login' if is_login else 'api'}", LOGIN_RATE_PER_MIN if is_login else RATE_PER_MIN):
            log_event("gateway.rate_limited", source_ip=client_ip, operation=f"{method} {upstream_path}")
            return _err("RATE_LIMITED", "Too many requests", 429)
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return _err("PAYLOAD_TOO_LARGE", "Request body too large", 413)

        # /api/x/<service>/... reaches one service directly (SRE tooling: failed-work, outbox)
        if upstream_path.startswith("/x/"):
            _, _, svc, rest = upstream_path.split("/", 3)
            base = SERVICES.get(svc)
            upstream_path = "/" + rest
        else:
            parts = upstream_path.strip("/").split("/")
            base = ROUTES.get(parts[1]) if len(parts) > 1 and parts[0] == "v1" else None
        if not base:
            return _err("NOT_FOUND", "Unknown API route", 404)

        role = "anonymous"
        if (method, upstream_path) not in PUBLIC:
            auth = request.headers.get("authorization", "")
            if not auth.lower().startswith("bearer "):
                metrics.auth_failures.add(1, {"reason": "missing_token", "service": SERVICE})
                log_event("access.denied", reason="missing_token", audit=True, source_ip=client_ip,
                          operation=f"{method} {upstream_path}")
                return _err("AUTH_INVALID", "Authentication required", 401)
            try:
                role = decode_token(auth[7:]).role
            except Exception:  # noqa: BLE001
                metrics.auth_failures.add(1, {"reason": "invalid_token", "service": SERVICE})
                log_event("access.denied", reason="invalid_token", audit=True, source_ip=client_ip,
                          operation=f"{method} {upstream_path}")
                return _err("AUTH_INVALID", "Invalid or expired token", 401)
        span.set_attribute("role", role)

        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
        headers["x-correlation-id"] = cid
        headers["x-forwarded-for"] = client_ip
        headers["x-forwarded-host"] = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
        headers["x-forwarded-proto"] = request.headers.get("x-forwarded-proto") or request.url.scheme
        body = await request.body()
        try:
            r = await client.request(method, base + upstream_path, params=request.query_params, content=body, headers=headers)
        except httpx.TimeoutException:
            span.set_attribute("status", 504)
            return _err("DEP_TIMEOUT", "Upstream service timed out", 504)
        except httpx.HTTPError:
            span.set_attribute("status", 503)
            log_event("gateway.upstream_unavailable", level=40, error_code="DEP_UNAVAILABLE", operation=f"{method} {upstream_path}")
            return _err("DEP_UNAVAILABLE", "Service temporarily unavailable", 503)
        span.set_attribute("status", r.status_code)
        log_event("gateway.request", operation=f"{method} {upstream_path.split('?')[0]}", status=r.status_code,
                  user_role=role, duration_ms=round((time.perf_counter() - start) * 1000, 1))
        out_headers = {k: v for k, v in r.headers.items() if k.lower() not in HOP | {"content-encoding"}}
        out_headers["x-correlation-id"] = cid
        return Response(content=r.content, status_code=r.status_code, headers=out_headers)


# ------------------------------------------------------------------ web UI (single-page app)
if os.path.isdir(STATIC_DIR):
    app.mount("/assets", StaticFiles(directory=os.path.join(STATIC_DIR, "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        candidate = os.path.join(STATIC_DIR, full_path)
        if full_path and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(STATIC_DIR, "index.html"))
