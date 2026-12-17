"""Request-scoped context (correlation id, caller role) shared by logs, spans and outgoing calls."""
from __future__ import annotations

import uuid
from contextvars import ContextVar

correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="")
user_role_var: ContextVar[str] = ContextVar("user_role", default="")
auth_token_var: ContextVar[str] = ContextVar("auth_token", default="")


def new_correlation_id() -> str:
    return "c-" + uuid.uuid4().hex[:12]


def get_correlation_id() -> str:
    cid = correlation_id_var.get()
    if not cid:
        cid = new_correlation_id()
        correlation_id_var.set(cid)
    return cid
