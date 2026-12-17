"""Pseudonymisation helpers (sections 6.1 and 7.12).

patient_ref is a keyed hash: support staff can follow a case across logs,
traces and events without ever seeing who the patient is.
"""
from __future__ import annotations

import hashlib
import hmac
import re

from .config import get_settings


def patient_ref(patient_id: str | None) -> str | None:
    if not patient_id:
        return None
    key = get_settings().PATIENT_REF_HMAC_KEY.encode()
    digest = hmac.new(key, str(patient_id).encode(), hashlib.sha256).hexdigest()
    return "p_" + digest[:10]


_PHONE = re.compile(r"(?<!\d)(\+?\d[\d\s-]{8,}\d)(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def mask_text(text: str) -> str:
    """Remove contact details from free text before it is logged or sent to a model."""
    text = _EMAIL.sub("[email]", text)
    text = _PHONE.sub("[phone]", text)
    return text


def mask_name(name: str | None) -> str:
    if not name:
        return ""
    parts = name.split()
    return " ".join(p[0] + "*" * (len(p) - 1) for p in parts)
