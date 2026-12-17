"""Identity and Access service: sign-in, RS256 JWT issue, roles, JWKS and sign-in audit (IAM-1, Phase 4)."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common import metrics
from common.app import create_service
from common.audit import audit
from common.auth import ROLES, Principal, any_user, require_role, set_local_public_key
from common.config import get_settings
from common.db import AuditLog, Base, get_session, session_factory, utcnow
from common.errors import AppError
from common.logging import log_event
from common.synthetic import DEMO_PASSWORD, USERS

SERVICE = "identity-service"


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(40))
    display_name: Mapped[str] = mapped_column(String(120))
    patient_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    active: Mapped[bool] = mapped_column(default=True)


class SigningKey(Base):
    __tablename__ = "signing_keys"
    kid: Mapped[str] = mapped_column(String(40), primary_key=True)
    private_pem: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


_key: dict = {}


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()


async def _load_key() -> None:
    """One RSA key shared by all replicas: kept in this service's database (Key Vault in production)."""
    async with session_factory()() as s:
        row = (await s.execute(select(SigningKey).order_by(SigningKey.created_at.desc()))).scalars().first()
        if row is None:
            pk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            pem = pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption()).decode()
            row = SigningKey(kid=uuid.uuid4().hex[:16], private_pem=pem)
            s.add(row)
            await s.commit()
    private = serialization.load_pem_private_key(row.private_pem.encode(), password=None)
    _key.update(kid=row.kid, private=private, public=private.public_key())
    set_local_public_key(private.public_key())


async def seed() -> None:
    await _load_key()
    s_ = get_settings()
    async with session_factory()() as s:
        if (await s.execute(select(func.count()).select_from(User))).scalar_one() > 0:
            return
        for username, name, role, pid, did in USERS:
            s.add(User(id=f"U-{username}", username=username, password_hash=_hash(DEMO_PASSWORD), role=role,
                       display_name=name, patient_id=pid, doctor_id=did))
        s.add(User(id="U-svc", username=s_.SERVICE_ACCOUNT_USER, password_hash=_hash(s_.SERVICE_ACCOUNT_PASSWORD),
                   role="service", display_name="Platform service account"))
        await s.commit()
    log_event("seed.users_created", count=len(USERS) + 1)


def issue_token(u: User) -> tuple[str, int]:
    s = get_settings()
    lifetime = s.JWT_LIFETIME_MIN * 60 if u.role != "service" else 3600
    now = datetime.now(timezone.utc)
    claims = {"sub": u.username, "role": u.role, "name": u.display_name, "iss": s.JWT_ISSUER, "aud": s.JWT_AUDIENCE,
              "iat": now, "exp": now + timedelta(seconds=lifetime), "jti": uuid.uuid4().hex}
    if u.patient_id:
        claims["patient_id"] = u.patient_id
    if u.doctor_id:
        claims["doctor_id"] = u.doctor_id
    token = jwt.encode(claims, _key["private"], algorithm="RS256", headers={"kid": _key["kid"]})
    return token, lifetime


router = APIRouter(prefix="/v1", tags=["identity"])


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=8, max_length=200)
    role: str
    display_name: str = Field(max_length=120)
    patient_id: str | None = None
    doctor_id: str | None = None


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, session: AsyncSession = Depends(get_session)):
    if not _key:
        await _load_key()
    u = (await session.execute(select(User).where(User.username == body.username))).scalar_one_or_none()
    if u is None or not u.active or not bcrypt.checkpw(body.password.encode(), u.password_hash.encode()):
        metrics.auth_failures.add(1, {"reason": "bad_credentials", "service": SERVICE})
        session.add(AuditLog(actor=body.username[:80], role="unknown", action="login", resource_type="session",
                             outcome="failed", source_ip=request.client.host if request.client else None))
        await session.commit()
        log_event("auth.login_failed", level=logging.WARNING, audit=True, reason="bad_credentials")
        raise AppError("AUTH_INVALID", "Invalid username or password", 401)
    token, lifetime = issue_token(u)
    p = Principal(sub=u.username, role=u.role)
    await audit(session, p, "login", "session", request=request, commit=True)
    return {"access_token": token, "token_type": "bearer", "expires_in": lifetime,
            "user": {"username": u.username, "role": u.role, "name": u.display_name,
                     "patient_id": u.patient_id, "doctor_id": u.doctor_id}}


@router.get("/auth/me")
async def me(p: Principal = Depends(any_user)):
    return {"username": p.sub, "role": p.role, "name": p.name, "patient_id": p.patient_id, "doctor_id": p.doctor_id}


@router.get("/auth/jwks")
async def jwks():
    if not _key:
        await _load_key()
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(_key["public"], as_dict=True)
    jwk.update(kid=_key["kid"], use="sig", alg="RS256")
    return {"keys": [jwk]}


@router.get("/auth/openid-configuration")
async def openid_configuration(request: Request):
    """Discovery document so API Management's validate-jwt policy can find the signing keys."""
    host = request.headers.get("x-forwarded-host") or request.url.netloc
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    return {"issuer": get_settings().JWT_ISSUER, "jwks_uri": f"{scheme}://{host}/api/v1/auth/jwks",
            "id_token_signing_alg_values_supported": ["RS256"], "response_types_supported": ["token"],
            "subject_types_supported": ["public"]}


@router.get("/roles")
async def roles():
    return {"roles": [r for r in ROLES if r != "service"]}


@router.post("/users", status_code=201)
async def create_user(body: UserIn, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("administrator", "receptionist"))):
    if body.role not in ROLES or body.role == "service":
        raise AppError("VALIDATION_ERROR", "Unknown role", 422)
    if p.role == "receptionist" and body.role != "patient":
        raise AppError("AUTH_FORBIDDEN", "Receptionists can only create patient accounts", 403)
    exists = (await session.execute(select(User).where(User.username == body.username))).scalar_one_or_none()
    if exists:
        raise AppError("DB_CONFLICT", "Username already exists", 409)
    u = User(id=f"U-{uuid.uuid4().hex[:8]}", username=body.username, password_hash=_hash(body.password),
             role=body.role, display_name=body.display_name, patient_id=body.patient_id, doctor_id=body.doctor_id)
    session.add(u)
    await audit(session, p, "create", "user", u.id, patient_id=body.patient_id, request=request)
    await session.commit()
    return {"id": u.id, "username": u.username, "role": u.role}


@router.get("/users")
async def list_users(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("administrator"))):
    rows = (await session.execute(select(User).order_by(User.role, User.username))).scalars().all()
    return [{"id": u.id, "username": u.username, "role": u.role, "name": u.display_name, "active": u.active} for u in rows]


@router.get("/audit")
async def sign_in_audit(session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role("administrator"))):
    rows = (await session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(200))).scalars().all()
    return [{"ts": r.ts, "actor": r.actor, "role": r.role, "action": r.action, "outcome": r.outcome,
             "source_ip": r.source_ip} for r in rows]


app = create_service(SERVICE, [router], seed=seed, title="Identity and Access Service",
                     description="Sign-in, token issue (RS256 JWT), roles and access audit", publishes=False)
