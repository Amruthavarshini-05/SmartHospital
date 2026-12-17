"""Minimal Agent-to-Agent (A2A) protocol support: agent cards and JSON-RPC `message/send`.

Server: each agent publishes /agents/<name>/.well-known/agent.json and accepts
JSON-RPC 2.0 at /agents/<name>/a2a. Client: `a2a_send()` discovers an agent card
and sends a task as a data part; the caller's token travels in the Authorization
header and the W3C traceparent header (auto-injected) keeps one end-to-end trace.
"""
from __future__ import annotations

import uuid

import httpx

from common.context import get_correlation_id
from common.errors import AppError
from common.telemetry import current_traceparent

PROTOCOL_VERSION = "0.3.0"


def agent_card(agent, base_url: str) -> dict:
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "name": agent.name,
        "description": agent.description,
        "url": f"{base_url}/agents/{agent.name}/a2a",
        "version": "1.0.0",
        "provider": {"organization": "CityCare Smart Hospital (training)"},
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["application/json", "text/plain"],
        "defaultOutputModes": ["application/json"],
        "skills": agent.skills,
        "x-autonomy": agent.autonomy,
        "x-title": agent.title,
    }


def task_response(request_id, context_id: str, result: dict) -> dict:
    state = {"needs_input": "input-required", "failed": "failed", "needs_approval": "input-required"}.get(result["status"], "completed")
    return {"jsonrpc": "2.0", "id": request_id, "result": {
        "kind": "task", "id": uuid.uuid4().hex, "contextId": context_id,
        "status": {"state": state, "message": {"role": "agent", "kind": "message", "messageId": uuid.uuid4().hex,
                                               "parts": [{"kind": "text", "text": result.get("message", "")}]}},
        "artifacts": [{"artifactId": uuid.uuid4().hex, "name": "result", "parts": [{"kind": "data", "data": result}]}]}}


def parse_request(body: dict) -> tuple[str, dict, str]:
    if body.get("jsonrpc") != "2.0" or body.get("method") != "message/send":
        raise AppError("A2A_BAD_REQUEST", "Only JSON-RPC 2.0 message/send is supported", 400)
    msg = body.get("params", {}).get("message", {})
    data, text = {}, ""
    for part in msg.get("parts", []):
        if part.get("kind") == "data":
            data.update(part.get("data") or {})
        elif part.get("kind") == "text":
            text += part.get("text", "")
    if text and "message" not in data.get("args", {}):
        data.setdefault("args", {})["message"] = text
    return data.get("task", "chat"), data, msg.get("contextId") or uuid.uuid4().hex


_cards: dict[str, dict] = {}


async def a2a_send(base_url: str, agent: str, task: str, args: dict, token: str, context: dict | None = None,
                   context_id: str | None = None, timeout: float = 60) -> dict:
    headers = {"Authorization": f"Bearer {token}", "x-correlation-id": get_correlation_id()}
    tp = current_traceparent()
    if tp:
        headers["traceparent"] = tp
    async with httpx.AsyncClient(timeout=timeout) as client:
        if agent not in _cards:
            r = await client.get(f"{base_url}/agents/{agent}/.well-known/agent.json")
            r.raise_for_status()
            _cards[agent] = r.json()
        url = _cards[agent]["url"]
        if not url.startswith(base_url):  # card advertises the public URL; call through the configured base
            url = f"{base_url}/agents/{agent}/a2a"
        payload = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send", "params": {"message": {
            "role": "user", "kind": "message", "messageId": uuid.uuid4().hex, "contextId": context_id or uuid.uuid4().hex,
            "parts": [{"kind": "data", "data": {"task": task, "args": args, "context": context or {}}}]}}}
        r = await client.post(url, json=payload, headers=headers)
    if r.status_code >= 400:
        raise AppError("A2A_ERROR", f"Agent {agent} returned {r.status_code}", 502)
    body = r.json()
    if "error" in body:
        raise AppError("A2A_ERROR", body["error"].get("message", "agent error"), 502)
    return body["result"]["artifacts"][0]["parts"][0]["data"]
