"""JWT validation and role checks inside every service (defence in depth, section 6.3).

The gateway validates the token first; each service validates it again and
enforces its own role and patient-scope rules. Deny by default.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import httpx
import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import metrics
from .config import get_settings
from .context import auth_token_var, user_role_var
from .errors import AppError
from .logging import log_event

ROLES = ["patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist",
         "billing_officer", "administrator", "sre", "service"]
STAFF = ["receptionist", "doctor", "nurse", "lab_technician", "pharmacist", "billing_officer", "administrator"]

_bearer = HTTPBearer(auto_error=False)
_jwks_cache: dict = {"keys": None, "at": 0.0}
_local_key = None


def set_local_public_key(key) -> None:
    """The identity service validates with its own key instead of fetching JWKS over HTTP."""
    global _local_key
    _local_key = key


@dataclass
class Principal:
    sub: str
    role: str
    name: str = ""
    patient_id: str | None = None
    doctor_id: str | None = None
    token: str = field(default="", repr=False)

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF


def _get_signing_key(token: str):
    if _local_key is not None:
        return _local_key
    s = get_settings()
    now = time.time()
    if not _jwks_cache["keys"] or now - _jwks_cache["at"] > 600:
        resp = httpx.get(s.JWT_PUBLIC_KEY_URL, timeout=5)
        resp.raise_for_status()
        _jwks_cache["keys"] = jwt.PyJWKSet.from_dict(resp.json())
        _jwks_cache["at"] = now
    kid = jwt.get_unverified_header(token).get("kid")
    for k in _jwks_cache["keys"].keys:
        if k.key_id == kid:
            return k.key
    _jwks_cache["keys"] = None  # key rotated: refetch next time
    raise jwt.InvalidTokenError("unknown signing key")


def decode_token(token: str) -> Principal:
    s = get_settings()
    claims = jwt.decode(token, _get_signing_key(token), algorithms=["RS256"],
                        audience=s.JWT_AUDIENCE, issuer=s.JWT_ISSUER)
    return Principal(sub=claims["sub"], role=claims["role"], name=claims.get("name", ""),
                     patient_id=claims.get("patient_id"), doctor_id=claims.get("doctor_id"), token=token)


def _deny(request: Request, reason: str, status: int, role: str = "anonymous") -> AppError:
    s = get_settings()
    metrics.auth_failures.add(1, {"reason": reason, "service": s.SERVICE_NAME})
    log_event("access.denied", level=logging.WARNING, reason=reason, user_role=role, audit=True,
              operation=f"{request.method} {request.url.path}",
              source_ip=request.client.host if request.client else None)
    code = "AUTH_INVALID" if status == 401 else "AUTH_FORBIDDEN"
    return AppError(code, "Authentication required" if status == 401 else "Forbidden for your role", status)


async def get_principal(request: Request,
                        creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> Principal:
    if creds is None or not creds.credentials:
        raise _deny(request, "missing_token", 401)
    try:
        p = decode_token(creds.credentials)
    except jwt.ExpiredSignatureError:
        raise _deny(request, "expired_token", 401)
    except Exception:
        raise _deny(request, "invalid_token", 401)
    user_role_var.set(p.role)
    auth_token_var.set(p.token)
    return p


def require_role(*roles: str):
    """FastAPI dependency: allow only the listed roles (plus nothing else: deny by default)."""

    async def _dep(request: Request, p: Principal = Depends(get_principal)) -> Principal:
        if roles and p.role not in roles:
            raise _deny(request, "role_not_allowed", 403, p.role)
        return p

    return _dep


any_user = require_role()


def ensure_patient_scope(request: Request, p: Principal, patient_id: str) -> None:
    """A patient may only touch their own records."""
    if p.role == "patient" and p.patient_id != patient_id:
        raise _deny(request, "patient_scope", 403, p.role)
