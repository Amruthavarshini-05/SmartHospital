"""Call the Billing explanation agent hosted in Foundry Agent Service (Phase 14, step 4).

Uses azure-ai-projects / azure-ai-agents with DefaultAzureCredential (az login locally,
managed identity on Azure). SDK names change between versions: this targets
azure-ai-projects 1.0.x and azure-ai-agents 1.1.x; check the current docs if it fails.
"""
from __future__ import annotations

import asyncio
import time

from common import metrics
from common.telemetry import tracer

from shared.config import agent_settings


def _ask_sync(prompt: str) -> str | None:
    from azure.ai.agents.models import ListSortOrder
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    s = agent_settings()
    project = AIProjectClient(endpoint=s.FOUNDRY_PROJECT_ENDPOINT, credential=DefaultAzureCredential())
    agents = project.agents
    thread = agents.threads.create()
    agents.messages.create(thread_id=thread.id, role="user", content=prompt)
    run = agents.runs.create_and_process(thread_id=thread.id, agent_id=s.FOUNDRY_AGENT_ID)
    if run.status != "completed":
        return None
    for m in agents.messages.list(thread_id=thread.id, order=ListSortOrder.DESCENDING):
        if m.role == "assistant" and m.text_messages:
            return m.text_messages[-1].text.value
    return None


async def ask_foundry_agent(prompt: str) -> str | None:
    t0 = time.perf_counter()
    with tracer.start_as_current_span("agent.run") as span:
        span.set_attribute("agent", "billing_insurance_foundry")
        span.set_attribute("hosting", "foundry-agent-service")
        try:
            out = await asyncio.to_thread(_ask_sync, prompt)
            status = "ok" if out else "failed"
        except Exception:  # noqa: BLE001
            out, status = None, "failed"
        span.set_attribute("status", status)
    metrics.agent_runs.add(1, {"agent": "billing_insurance_foundry", "status": status})
    metrics.agent_duration_ms.record((time.perf_counter() - t0) * 1000, {"agent": "billing_insurance_foundry"})
    return out
