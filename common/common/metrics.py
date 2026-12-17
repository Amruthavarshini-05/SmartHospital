"""Custom metric catalogue (section 7.3). Names are fixed so every dashboard matches.

Dimensions are low-cardinality only: never patient ids or names.
"""
from __future__ import annotations

from typing import Callable, Iterable

from opentelemetry.metrics import CallbackOptions, Observation

from .telemetry import meter

appointments_booked = meter.create_counter("sh.appointments.booked", description="Appointments booked")
appointments_noshow = meter.create_counter("sh.appointments.noshow", description="No-shows")
opd_wait_ms = meter.create_histogram("sh.opd.wait_ms", unit="ms", description="Check-in to consultation start")
lab_turnaround_ms = meter.create_histogram("sh.lab.turnaround_ms", unit="ms", description="Order to result")
lab_critical_alerts = meter.create_counter("sh.lab.critical_alerts", description="Critical value alerts by status")
prescriptions_issued = meter.create_counter("sh.prescriptions.issued")
pharmacy_stock_low = meter.create_counter("sh.pharmacy.stock_low")
invoices_generated = meter.create_counter("sh.invoices.generated")
events_published = meter.create_counter("sh.events.published")
events_consumed = meter.create_counter("sh.events.consumed")
events_dead_lettered = meter.create_counter("sh.events.dead_lettered")
events_latency_ms = meter.create_histogram("sh.events.latency_ms", unit="ms")
agent_runs = meter.create_counter("sh.agent.runs")
agent_duration_ms = meter.create_histogram("sh.agent.duration_ms", unit="ms")
agent_guardrail_blocks = meter.create_counter("sh.agent.guardrail_blocks")
agent_approvals = meter.create_counter("sh.agent.approvals")
agent_approval_wait_ms = meter.create_histogram("sh.agent.approval_wait_ms", unit="ms")
llm_tokens = meter.create_counter("sh.llm.tokens")
llm_errors = meter.create_counter("sh.llm.errors")
auth_failures = meter.create_counter("sh.auth.failures")
outbox_backlog_cb: list[Callable[[], int]] = []


def register_gauge(name: str, callback: Callable[[], Iterable[tuple[float, dict]]], description: str = "") -> None:
    """Register an observable gauge, e.g. sh.beds.occupancy_ratio per ward."""

    def _cb(_options: CallbackOptions):
        return [Observation(v, attrs) for v, attrs in callback()]

    meter.create_observable_gauge(name, callbacks=[_cb], description=description)
