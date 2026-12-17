"""Configuration loader. Values come from environment variables (Appendix B).

Locally they come from `.env` via docker compose; on Azure they come from
Container Apps secrets that reference Key Vault.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    SERVICE_NAME: str = "unknown-service"
    LOG_LEVEL: str = "INFO"
    ENVIRONMENT: str = "local"

    # Data
    DATABASE_URL: str = "sqlite+aiosqlite:///./local.db"
    SEED_SYNTHETIC_DATA: bool = True

    # Messaging: rabbitmq (local), servicebus (Azure), memory (tests)
    BUS_BACKEND: str = "rabbitmq"
    RABBITMQ_URL: str = "amqp://guest:guest@rabbitmq:5672/"
    SERVICEBUS_CONNECTION_STRING: str = ""
    SERVICEBUS_NAMESPACE: str = ""  # e.g. sb-smarthosp123.servicebus.windows.net (managed identity)
    SUBSCRIPTION_NAME: str = ""     # defaults to SERVICE_NAME
    MAX_DELIVERY_COUNT: int = 5
    OUTBOX_POLL_SECONDS: float = 1.0

    # Auth
    JWT_ISSUER: str = "smart-hospital-identity"
    JWT_AUDIENCE: str = "smart-hospital"
    JWT_PUBLIC_KEY_URL: str = "http://identity:8000/v1/auth/jwks"
    JWT_LIFETIME_MIN: int = 30
    SERVICE_ACCOUNT_USER: str = "svc-platform"
    SERVICE_ACCOUNT_PASSWORD: str = "ChangeMe-Service-123"

    # Privacy
    PATIENT_REF_HMAC_KEY: str = "local-dev-only-change-me"

    # Telemetry
    APPLICATIONINSIGHTS_CONNECTION_STRING: str = ""
    OTEL_EXPORTER_OTLP_ENDPOINT: str = ""

    # Service URLs (internal)
    IDENTITY_URL: str = "http://identity:8000"
    PATIENT_URL: str = "http://patient:8000"
    DOCTOR_URL: str = "http://doctor:8000"
    APPOINTMENT_URL: str = "http://appointment:8000"
    EMR_URL: str = "http://emr:8000"
    LAB_URL: str = "http://lab:8000"
    PHARMACY_URL: str = "http://pharmacy:8000"
    BILLING_URL: str = "http://billing:8000"
    BED_URL: str = "http://bed:8000"
    NOTIFICATION_URL: str = "http://notification:8000"
    ORCHESTRATOR_URL: str = "http://orchestrator:8000"
    AGENTS_URL: str = "http://agents:8000"
    MCP_URL: str = "http://mcp:8000"

    # Resilience
    HTTP_TIMEOUT_SECONDS: float = 5.0
    HTTP_RETRIES: int = 3

    # Domain targets
    CRITICAL_ACK_TARGET_SEC: int = 300


@lru_cache
def get_settings() -> Settings:
    return Settings()
