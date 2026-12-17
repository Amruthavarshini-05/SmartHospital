"""MCP client used by every agent. Agents never touch databases: they call curated MCP tools
exposed by each service's MCP server, forwarding the caller's identity (Authorization header).
"""
from __future__ import annotations

import json
import logging
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from common.config import get_settings
from common.context import get_correlation_id
from common.errors import AppError
from common.logging import log_event
from common.telemetry import current_traceparent, tracer

from .guardrails import tool_allowed

SERVER_FOR_TOOL = {
    "search_slots": "appointment", "book_appointment": "appointment", "reschedule": "appointment", "cancel": "appointment",
    "list_my_appointments": "appointment", "list_departments": "appointment",
    "get_patient_contact": "patient",
    "get_encounter": "emr", "get_vitals": "emr", "get_allergies": "emr", "get_orders": "emr", "create_triage_note": "emr",
    "save_summary_draft": "emr", "get_admission_record": "emr", "save_discharge_draft": "emr", "get_results": "lab",
    "get_result": "lab", "get_reference_range": "lab", "save_explanation_draft": "lab", "list_critical_alerts": "lab",
    "mark_alert_sent": "lab", "notify_doctor": "notify",
    "get_prescription": "pharmacy", "check_stock": "pharmacy", "save_safety_review": "pharmacy",
    "get_invoice": "billing", "get_charges": "billing", "precheck_claim": "billing", "list_invoices": "billing",
    "generate_invoice": "billing",
    "query_metrics": "operations", "get_occupancy": "operations", "get_waiting_times": "operations",
    "get_stock_alerts": "operations", "get_lab_stats": "operations", "get_billing_stats": "operations",
}


class ToolError(AppError):
    def __init__(self, message: str, status: int = 400, code: str = "TOOL_ERROR"):
        super().__init__(code, message, status)


async def call_tool(agent: str, tool: str, args: dict, token: str):
    """Call one MCP tool as the user (token) after the agent's allow-list check."""
    if not tool_allowed(agent, tool):
        raise ToolError(f"Tool {tool} is not allowed for agent {agent}", 403, "GUARDRAIL_BLOCKED")
    server = SERVER_FOR_TOOL[tool]
    url = f"{get_settings().MCP_URL}/{server}/mcp"
    headers = {"Authorization": f"Bearer {token}", "x-correlation-id": get_correlation_id()}
    tp = current_traceparent()
    if tp:
        headers["traceparent"] = tp
    t0 = time.perf_counter()
    with tracer.start_as_current_span("tool.call") as span:
        span.set_attribute("tool", tool)
        span.set_attribute("agent", agent)
        try:
            async with streamablehttp_client(url, headers=headers, timeout=20) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool, args)
        except Exception as e:  # noqa: BLE001
            span.set_attribute("status", "error")
            log_event("tool.call_failed", level=logging.WARNING, agent=agent, tool=tool, error=type(e).__name__)
            raise ToolError(f"Tool {tool} unavailable: {type(e).__name__}", 503, "DEP_UNAVAILABLE") from e
        ms = round((time.perf_counter() - t0) * 1000)
        span.set_attribute("duration_ms", ms)
        text = "".join(getattr(c, "text", "") for c in (result.content or []))
        if result.isError:
            span.set_attribute("status", "error")
            log_event("tool.call_error", level=logging.WARNING, agent=agent, tool=tool, duration_ms=ms)
            raise ToolError(text[:300] or f"{tool} failed", 400)
        span.set_attribute("status", "ok")
        log_event("tool.called", agent=agent, tool=tool, duration_ms=ms)
        sc = result.structuredContent
        if sc is not None:
            return sc["result"] if isinstance(sc, dict) and set(sc) == {"result"} else sc
        try:
            return json.loads(text)
        except Exception:  # noqa: BLE001
            return text
