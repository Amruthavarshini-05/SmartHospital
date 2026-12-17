"""Base agent: every agent inherits telemetry (agent.run span, sh.agent.* metrics), output
guardrails, audit logging and its MCP tool allow-list (Phase 12, step 5)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from common import metrics
from common.auth import Principal, decode_token
from common.logging import log_event
from common.telemetry import tracer

from .guardrails import DISCLAIMER, diagnosis_filter, leakage_filter
from .mcp_client import call_tool


@dataclass
class AgentResult:
    status: str = "ok"                      # ok | needs_input | needs_approval | blocked | escalated | failed
    message: str = ""                       # text for the user
    data: dict = field(default_factory=dict)
    citations: list[str] = field(default_factory=list)
    approval: dict | None = None            # {kind, role, target_doctor_id, title, summary, draft, action}
    ai_generated: bool = True
    mode: str = "llm"                       # llm | rules (fallback)

    def to_dict(self) -> dict:
        return {"status": self.status, "message": self.message, "data": self.data, "citations": self.citations,
                "approval": self.approval, "ai_generated": self.ai_generated, "mode": self.mode}


class BaseAgent:
    name = "base"
    title = "Base agent"
    description = ""
    autonomy = "L1"
    skills: list[dict] = []
    patient_facing = False

    async def tool(self, tool: str, args: dict, token: str) -> Any:
        return await call_tool(self.name, tool, args, token)

    async def handle(self, task: str, args: dict, caller: Principal, context: dict) -> AgentResult:  # pragma: no cover
        raise NotImplementedError

    async def run(self, task: str, args: dict, token: str, context: dict | None = None) -> dict:
        caller = decode_token(token)
        t0 = time.perf_counter()
        status = "ok"
        with tracer.start_as_current_span("agent.run") as span:
            span.set_attribute("agent", self.name)
            span.set_attribute("intent", task)
            try:
                result = await self.handle(task, args or {}, caller, context or {})
                if self.patient_facing and result.message and result.status not in ("escalated",):
                    result.message, blocked = diagnosis_filter(result.message, self.name)
                    if blocked:
                        result.status = "blocked"
                result.message = leakage_filter(result.message)
                status = "blocked" if result.status == "blocked" else "ok"
            except Exception as e:  # noqa: BLE001
                status = "failed"
                span.record_exception(e)
                log_event("agent.failed", level=logging.ERROR, agent=self.name, task=task,
                          error_code=getattr(e, "code", "AGENT_ERROR"), error=str(e)[:200])
                result = AgentResult(status="failed", message=_friendly_error(e), mode="error")
            span.set_attribute("status", status)
        ms = (time.perf_counter() - t0) * 1000
        metrics.agent_runs.add(1, {"agent": self.name, "status": status})
        metrics.agent_duration_ms.record(ms, {"agent": self.name})
        log_event("agent.run", agent=self.name, task=task, status=result.status, mode=result.mode,
                  duration_ms=round(ms), user_role=caller.role)
        out = result.to_dict()
        out["agent"] = self.name
        out["disclaimer"] = DISCLAIMER if self.autonomy in ("L1", "L2") else None
        return out


def _friendly_error(e: Exception) -> str:
    msg = getattr(e, "message", "") or str(e)
    if "Patient confirmation" in msg:
        return "I need your confirmation before I make that change."
    if getattr(e, "status", 0) == 409:
        return msg
    if getattr(e, "status", 0) == 403:
        return "You don't have access to that information."
    return "Sorry, I couldn't complete that right now. Please try again, or contact the reception desk."
