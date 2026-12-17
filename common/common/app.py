"""Service template (Phase 3). `create_service(...)` gives every service the same standards:

* /health (liveness) and /ready (database + message bus) probes
* correlation-id middleware and structured request logs
* consistent error format, OpenAPI docs, /v1 routers
* telemetry, outbox relay, idempotent event consumers
* /v1/admin/failed-work list and re-drive endpoints
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Awaitable, Callable, Iterable

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.middleware.base import BaseHTTPMiddleware

from .auth import Principal, require_role
from .bus import get_bus
from .config import get_settings
from .context import correlation_id_var, new_correlation_id
from .db import FailedWork, check_db, get_engine, init_db, session_factory
from .errors import AppError, install_error_handlers
from .events import EventHandler, OutboxRelay, make_consumer, mark_failed_redriven, on_dead_letter
from .logging import log_event, setup_logging
from .telemetry import instrument_app, setup_telemetry
from .topology import EVENT_TOPICS


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        cid = request.headers.get("x-correlation-id") or new_correlation_id()
        correlation_id_var.set(cid)
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["x-correlation-id"] = cid
        path = request.url.path
        if path not in ("/health", "/ready", "/metrics"):
            log_event("http.request", operation=f"{request.method} {path}", status=response.status_code,
                      duration_ms=round((time.perf_counter() - start) * 1000, 1))
        return response


def create_service(
    name: str,
    routers: Iterable[APIRouter],
    consumers: dict[str, EventHandler] | None = None,
    seed: Callable[[], Awaitable[None]] | None = None,
    background: Iterable[Callable[[], Awaitable[None]]] = (),
    title: str | None = None,
    description: str = "",
    publishes: bool = True,
) -> FastAPI:
    s = get_settings()
    setup_logging(name, s.LOG_LEVEL)
    setup_telemetry(name)
    relay = OutboxRelay()
    tasks: list[asyncio.Task] = []

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for attempt in range(30):
            try:
                await init_db()
                break
            except Exception as e:  # noqa: BLE001
                log_event("db.init_retry", level=logging.WARNING, attempt=attempt, error=str(e)[:150])
                await asyncio.sleep(2)
        if seed and s.SEED_SYNTHETIC_DATA:
            try:
                await seed()
            except Exception as e:  # noqa: BLE001
                log_event("seed.failed", level=logging.ERROR, error=str(e)[:300])
        bus = get_bus()
        await bus.start()
        if publishes:
            relay.start()
        if consumers:
            subscription = s.SUBSCRIPTION_NAME or name
            topics = sorted({EVENT_TOPICS[e] for e in consumers})
            handler = make_consumer(subscription, consumers)
            for t in topics:
                await bus.subscribe(t, subscription, handler, on_dead_letter)
        for fn in background:
            tasks.append(asyncio.create_task(fn()))
        log_event("service.started", version="1.0")
        yield
        for t in tasks:
            t.cancel()
        try:
            await bus.stop()
        except Exception:  # noqa: BLE001
            pass

    app = FastAPI(title=title or name, version="1.0", description=description, lifespan=lifespan,
                  docs_url="/docs", openapi_url="/openapi.json")
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    instrument_app(app, get_engine())
    app.state.relay = relay

    @app.get("/health", tags=["ops"])
    async def health():
        return {"status": "ok", "service": name}

    @app.get("/ready", tags=["ops"])
    async def ready():
        checks = {}
        try:
            await check_db()
            checks["database"] = "ok"
        except Exception:  # noqa: BLE001
            checks["database"] = "down"
        checks["bus"] = "ok" if get_bus().healthy else "down"
        ok = all(v == "ok" for v in checks.values())
        return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503)

    admin = APIRouter(prefix="/v1/admin", tags=["ops"])

    @admin.get("/failed-work")
    async def list_failed(p: Principal = Depends(require_role("administrator", "sre"))):
        async with session_factory()() as session:
            rows = (await session.execute(select(FailedWork).order_by(FailedWork.id.desc()).limit(100))).scalars().all()
            return [{"id": r.id, "kind": r.kind, "topic": r.topic, "event_type": r.event_type, "error": r.error,
                     "status": r.status, "created_at": r.created_at} for r in rows]

    @admin.post("/failed-work/{item_id}/redrive")
    async def redrive(item_id: int, p: Principal = Depends(require_role("administrator", "sre"))):
        if not consumers:
            raise AppError("NOT_SUPPORTED", "This service has no event consumers", 400)
        handler = make_consumer(s.SUBSCRIPTION_NAME or name, consumers)
        async with session_factory()() as session:
            item = await session.get(FailedWork, item_id)
            if not item or item.status != "open":
                raise AppError("NOT_FOUND", "open failed-work item not found", 404)
            payload = item.payload
        await handler(payload, 1)  # raises if still failing; item stays open
        async with session_factory()() as session:
            await mark_failed_redriven(session, item_id)
            await session.commit()
        log_event("failed_work.redriven", item_id=item_id)
        return {"status": "redriven", "id": item_id}

    @admin.get("/outbox")
    async def outbox_status(p: Principal = Depends(require_role("administrator", "sre"))):
        return {"pending": await relay.backlog()}

    app.include_router(admin)
    for r in routers:
        app.include_router(r)
    return app


def json_load(text: str | None, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        return default
