"""Azure OpenAI access with telemetry, token budgets and graceful fallback.

* llm.call spans carry deployment and token counts, never prompt text (section 7.5)
* sh.llm.tokens / sh.llm.errors metrics (section 7.3)
* per-request max tokens and a daily token budget per agent (section 7.9)
* if the model is not configured, throttled or failing, callers get `None`
  and use their deterministic rule-based path instead (runbook: LLM throttling)
"""
from __future__ import annotations

import logging
import time
from datetime import date
from typing import Type, TypeVar

from pydantic import BaseModel

from common import metrics
from common.logging import log_event
from common.telemetry import tracer

from .config import agent_settings

T = TypeVar("T", bound=BaseModel)
_usage: dict[tuple[str, str], int] = {}
_chat = None
_embed = None


def _token_provider():
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider

    return get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")


def chat_model():
    global _chat
    s = agent_settings()
    if not s.llm_enabled:
        return None
    if _chat is None:
        from langchain_openai import AzureChatOpenAI

        kwargs = dict(azure_endpoint=s.AOAI_ENDPOINT, azure_deployment=s.CHAT_DEPLOYMENT, api_version=s.AOAI_API_VERSION,
                      temperature=s.LLM_TEMPERATURE, max_tokens=s.MAX_TOKENS_PER_REQUEST, timeout=30, max_retries=2)
        if s.AOAI_API_KEY:
            kwargs["api_key"] = s.AOAI_API_KEY
        else:
            kwargs["azure_ad_token_provider"] = _token_provider()
        _chat = AzureChatOpenAI(**kwargs)
    return _chat


def embeddings_model():
    global _embed
    s = agent_settings()
    if not (s.AOAI_ENDPOINT and s.EMBED_DEPLOYMENT):
        return None
    if _embed is None:
        from langchain_openai import AzureOpenAIEmbeddings

        kwargs = dict(azure_endpoint=s.AOAI_ENDPOINT, azure_deployment=s.EMBED_DEPLOYMENT, api_version=s.AOAI_API_VERSION)
        if s.AOAI_API_KEY:
            kwargs["api_key"] = s.AOAI_API_KEY
        else:
            kwargs["azure_ad_token_provider"] = _token_provider()
        _embed = AzureOpenAIEmbeddings(**kwargs)
    return _embed


def _budget_ok(agent: str) -> bool:
    used = _usage.get((agent, date.today().isoformat()), 0)
    if used >= agent_settings().DAILY_TOKEN_BUDGET:
        log_event("llm.budget_exceeded", level=logging.WARNING, agent=agent, error_code="LLM_BUDGET")
        return False
    return True


def _record(agent: str, msg) -> tuple[int, int]:
    s = agent_settings()
    usage = getattr(msg, "usage_metadata", None) or {}
    tin, tout = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    key = (agent, date.today().isoformat())
    _usage[key] = _usage.get(key, 0) + tin + tout
    metrics.llm_tokens.add(tin, {"deployment": s.CHAT_DEPLOYMENT, "kind": "prompt", "agent": agent})
    metrics.llm_tokens.add(tout, {"deployment": s.CHAT_DEPLOYMENT, "kind": "completion", "agent": agent})
    return tin, tout


def _error_code(e: Exception) -> str:
    name = type(e).__name__.lower()
    text = str(e).lower()
    if "ratelimit" in name or "429" in text:
        return "429"
    if "timeout" in name:
        return "timeout"
    if "content_filter" in text or "contentfilter" in name:
        return "filter"
    if "notfound" in name or "deploymentnotfound" in text or "404" in text:
        return "deployment"
    return "error"


async def llm_structured(agent: str, system: str, user: str, schema: Type[T]) -> T | None:
    """Ask the model for a typed answer. Returns None if unavailable (caller falls back to rules)."""
    model = chat_model()
    if model is None or not _budget_ok(agent):
        return None
    s = agent_settings()
    with tracer.start_as_current_span("llm.call") as span:
        span.set_attribute("deployment", s.CHAT_DEPLOYMENT)
        span.set_attribute("agent", agent)
        t0 = time.perf_counter()
        try:
            runnable = model.with_structured_output(schema, method="function_calling", include_raw=True)
            out = await runnable.ainvoke([("system", system), ("user", user)])
        except Exception as e:  # noqa: BLE001
            code = _error_code(e)
            metrics.llm_errors.add(1, {"code": code})
            span.set_attribute("error.code", f"LLM_{code.upper()}")
            log_event("llm.error", level=logging.WARNING, agent=agent, error_code="LLM_RATE_LIMIT" if code == "429" else
                      "LLM_TIMEOUT" if code == "timeout" else "LLM_ERROR", code=code)
            return None
        tin, tout = _record(agent, out.get("raw"))
        span.set_attribute("tokens_in", tin)
        span.set_attribute("tokens_out", tout)
        span.set_attribute("latency_ms", round((time.perf_counter() - t0) * 1000))
        parsed = out.get("parsed")
        if parsed is None:
            metrics.llm_errors.add(1, {"code": "parse"})
        return parsed


async def llm_text(agent: str, system: str, user: str) -> str | None:
    model = chat_model()
    if model is None or not _budget_ok(agent):
        return None
    s = agent_settings()
    with tracer.start_as_current_span("llm.call") as span:
        span.set_attribute("deployment", s.CHAT_DEPLOYMENT)
        span.set_attribute("agent", agent)
        try:
            msg = await model.ainvoke([("system", system), ("user", user)])
        except Exception as e:  # noqa: BLE001
            code = _error_code(e)
            metrics.llm_errors.add(1, {"code": code})
            log_event("llm.error", level=logging.WARNING, agent=agent, code=code)
            return None
        tin, tout = _record(agent, msg)
        span.set_attribute("tokens_in", tin)
        span.set_attribute("tokens_out", tout)
        return str(msg.content)
