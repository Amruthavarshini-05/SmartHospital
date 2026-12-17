"""Event envelope, outbox pattern and idempotent consumers (section 4.3, Phase 8).

* `add_event(session, ...)` writes the event into the outbox table inside the
  caller's transaction, so the business change and the event commit together.
* `OutboxRelay` publishes pending outbox rows to the bus and marks them sent.
* `make_consumer(...)` validates the envelope, skips duplicates, continues the
  producer's trace, runs the handler and records the event as processed in one
  transaction.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Awaitable, Callable

from opentelemetry.trace import SpanKind
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from . import metrics
from .bus import PoisonMessage, dumps, get_bus
from .config import get_settings
from .context import correlation_id_var, get_correlation_id
from .db import FailedWork, OutboxEvent, ProcessedEvent, is_postgres, session_factory, utcnow
from .logging import log_event
from .privacy import patient_ref
from .telemetry import context_from_traceparent, current_traceparent, tracer
from .topology import topic_for

REQUIRED = ("event_id", "event_type", "event_version", "occurred_at", "producer", "data")
EventHandler = Callable[[AsyncSession, dict], Awaitable[None]]


def build_envelope(event_type: str, data: dict, patient_id: str | None = None, version: int = 1) -> dict:
    return {
        "event_id": uuid.uuid4().hex,
        "event_type": event_type,
        "event_version": version,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "producer": get_settings().SERVICE_NAME,
        "correlation_id": get_correlation_id(),
        "traceparent": current_traceparent(),
        "patient_ref": patient_ref(patient_id),
        "data": data,  # identifiers and references only: never names or clinical free text
    }


async def add_event(session: AsyncSession, event_type: str, data: dict, patient_id: str | None = None) -> dict:
    env = build_envelope(event_type, data, patient_id)
    session.add(OutboxEvent(event_id=env["event_id"], event_type=event_type, topic=topic_for(event_type),
                            payload=dumps(env)))
    return env


class OutboxRelay:
    """Polls the outbox and publishes unsent rows. Safe with several replicas on PostgreSQL (SKIP LOCKED)."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        s = get_settings()
        while True:
            try:
                await self.relay_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log_event("outbox.relay_error", level=logging.ERROR, error_code="EVENT_PUBLISH_FAILED",
                          error=str(e)[:200])
            await asyncio.sleep(s.OUTBOX_POLL_SECONDS)

    async def relay_once(self) -> int:
        bus = get_bus()
        async with session_factory()() as session:
            q = select(OutboxEvent).where(OutboxEvent.status == "pending").order_by(OutboxEvent.id).limit(50)
            if is_postgres():
                q = q.with_for_update(skip_locked=True)
            rows = (await session.execute(q)).scalars().all()
            for row in rows:
                env = json.loads(row.payload)
                ctx = context_from_traceparent(env.get("traceparent"))
                with tracer.start_as_current_span("event.publish", context=ctx, kind=SpanKind.PRODUCER) as span:
                    span.set_attribute("event_type", row.event_type)
                    span.set_attribute("event_id", row.event_id)
                    span.set_attribute("messaging.destination.name", row.topic)
                    try:
                        await bus.publish(row.topic, row.payload, row.event_id, row.event_type)
                    except Exception:
                        row.attempts += 1
                        raise
                row.status, row.sent_at = "sent", utcnow()
                metrics.events_published.add(1, {"event_type": row.event_type, "service": get_settings().SERVICE_NAME})
                log_event("event.published", event_type=row.event_type, event_id=row.event_id,
                          patient_ref=env.get("patient_ref"))
            await session.commit()
            return len(rows)

    async def backlog(self) -> int:
        from sqlalchemy import func

        async with session_factory()() as session:
            return (await session.execute(select(func.count()).select_from(OutboxEvent)
                                          .where(OutboxEvent.status == "pending"))).scalar_one()


def parse_envelope(body: str) -> dict:
    try:
        env = json.loads(body)
    except json.JSONDecodeError as e:
        raise PoisonMessage(f"not JSON: {e}") from e
    if not isinstance(env, dict) or any(k not in env for k in REQUIRED) or not isinstance(env.get("data"), dict):
        raise PoisonMessage("envelope missing required fields")
    return env


def make_consumer(subscription: str, handlers: dict[str, EventHandler]):
    """Return a bus handler that dispatches by event_type with idempotency and trace continuation."""
    service = get_settings().SERVICE_NAME

    async def handle(body: str, delivery_count: int) -> None:
        env = parse_envelope(body)
        handler = handlers.get(env["event_type"])
        if handler is None:
            return  # not interesting for this service; acknowledge
        correlation_id_var.set(env.get("correlation_id") or "")
        ctx = context_from_traceparent(env.get("traceparent"))
        with tracer.start_as_current_span("event.consume", context=ctx, kind=SpanKind.CONSUMER) as span:
            span.set_attribute("event_type", env["event_type"])
            span.set_attribute("event_id", env["event_id"])
            span.set_attribute("delivery_count", delivery_count)
            async with session_factory()() as session:
                seen = await session.get(ProcessedEvent, (env["event_id"], subscription))
                if seen:
                    log_event("event.duplicate_ignored", event_type=env["event_type"], event_id=env["event_id"])
                    return
                try:
                    await handler(session, env)
                    session.add(ProcessedEvent(event_id=env["event_id"], subscription=subscription))
                    await session.commit()
                except Exception as e:
                    await session.rollback()
                    span.record_exception(e)
                    log_event("event.consume_failed", level=logging.WARNING, event_type=env["event_type"],
                              event_id=env["event_id"], delivery_count=delivery_count,
                              error_code=getattr(e, "code", "HANDLER_ERROR"), error=str(e)[:200])
                    raise
        metrics.events_consumed.add(1, {"event_type": env["event_type"], "service": service})
        try:
            occurred = datetime.fromisoformat(env["occurred_at"])
            metrics.events_latency_ms.record((datetime.now(timezone.utc) - occurred).total_seconds() * 1000,
                                             {"event_type": env["event_type"]})
        except Exception:  # noqa: BLE001
            pass
        log_event("event.consumed", event_type=env["event_type"], event_id=env["event_id"],
                  patient_ref=env.get("patient_ref"))

    return handle


async def on_dead_letter(topic: str, body: str, reason: str) -> None:
    """Record a dead-lettered message in failed_work so it can be reviewed and re-driven."""
    try:
        env = json.loads(body)
        etype = env.get("event_type") if isinstance(env, dict) else None
    except Exception:  # noqa: BLE001
        etype = None
    metrics.events_dead_lettered.add(1, {"event_type": etype or "malformed", "service": get_settings().SERVICE_NAME})
    log_event("event.dead_lettered", level=logging.ERROR, error_code="EVENT_DEAD_LETTER", topic=topic,
              event_type=etype or "malformed", reason=reason[:200])
    async with session_factory()() as session:
        session.add(FailedWork(kind="dead_lettered_event", topic=topic, event_type=etype, payload=body[:20000],
                               error=reason[:400]))
        await session.commit()


async def mark_failed_redriven(session: AsyncSession, item_id: int) -> None:
    await session.execute(update(FailedWork).where(FailedWork.id == item_id)
                          .values(status="redriven", redriven_at=utcnow()))
