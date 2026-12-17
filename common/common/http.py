"""Resilient service-to-service HTTP (section 2.3 Resilience, 4.4 standards).

Every call has a timeout. Idempotent calls (GET/PUT/DELETE) retry with
exponential backoff. A circuit breaker per downstream opens after repeated
failures and fails fast with DEP_UNAVAILABLE until it cools down.
"""
from __future__ import annotations

import asyncio
import logging
import time

import httpx

from .config import get_settings
from .context import auth_token_var, get_correlation_id
from .errors import AppError
from .logging import log_event


class CircuitBreaker:
    def __init__(self, name: str, threshold: int = 5, cooldown: float = 30.0):
        self.name, self.threshold, self.cooldown = name, threshold, cooldown
        self.failures, self.opened_at = 0, 0.0

    def allow(self) -> bool:
        if self.failures < self.threshold:
            return True
        if time.monotonic() - self.opened_at > self.cooldown:
            return True  # half-open: let one call through
        return False

    def success(self) -> None:
        self.failures = 0

    def failure(self) -> None:
        self.failures += 1
        if self.failures == self.threshold:
            self.opened_at = time.monotonic()
            log_event("circuit.opened", level=logging.WARNING, dependency=self.name)


_breakers: dict[str, CircuitBreaker] = {}
_client: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=get_settings().HTTP_TIMEOUT_SECONDS)
    return _client


class ServiceClient:
    def __init__(self, base_url: str, name: str):
        self.base_url, self.name = base_url.rstrip("/"), name
        self.breaker = _breakers.setdefault(name, CircuitBreaker(name))

    async def request(self, method: str, path: str, *, token: str | None = None, json=None, params=None,
                      timeout: float | None = None) -> dict | list:
        s = get_settings()
        if not self.breaker.allow():
            raise AppError("DEP_UNAVAILABLE", f"{self.name} temporarily unavailable (circuit open)", 503)
        headers = {"x-correlation-id": get_correlation_id()}
        tok = token or auth_token_var.get()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        retries = s.HTTP_RETRIES if method in ("GET", "PUT", "DELETE") else 1
        last: Exception | None = None
        for attempt in range(retries):
            try:
                resp = await _shared_client().request(method, self.base_url + path, json=json, params=params,
                                                      headers=headers, timeout=timeout or s.HTTP_TIMEOUT_SECONDS)
                if resp.status_code >= 500:
                    raise httpx.HTTPStatusError("server error", request=resp.request, response=resp)
                self.breaker.success()
                if resp.status_code >= 400:
                    try:
                        err = resp.json().get("error", {})
                    except Exception:  # noqa: BLE001
                        err = {}
                    raise AppError(err.get("code", "DEPENDENCY_ERROR"), err.get("message", f"{self.name} returned {resp.status_code}"),
                                   resp.status_code, err.get("details"))
                return resp.json() if resp.content else {}
            except AppError:
                raise
            except httpx.TimeoutException as e:
                last = e
                code = "DEP_TIMEOUT"
            except (httpx.HTTPError, OSError) as e:
                last = e
                code = "DEP_UNAVAILABLE"
            self.breaker.failure()
            log_event("dependency.call_failed", level=logging.WARNING, dependency=self.name, error_code=code,
                      attempt=attempt + 1, operation=f"{method} {path}")
            if attempt + 1 < retries:
                await asyncio.sleep(0.2 * (2 ** attempt))
        raise AppError(code, f"{self.name} call failed: {type(last).__name__}", 503 if code == "DEP_UNAVAILABLE" else 504)

    async def get(self, path, **kw):
        return await self.request("GET", path, **kw)

    async def post(self, path, **kw):
        return await self.request("POST", path, **kw)

    async def put(self, path, **kw):
        return await self.request("PUT", path, **kw)


class ServiceToken:
    """Token for background work (event consumers, agents) that runs without a user: the platform service account."""

    def __init__(self) -> None:
        self._token, self._exp = "", 0.0
        self._lock = asyncio.Lock()

    async def get(self) -> str:
        async with self._lock:
            if self._token and time.time() < self._exp - 60:
                return self._token
            s = get_settings()
            data = await ServiceClient(s.IDENTITY_URL, "identity").post(
                "/v1/auth/login", json={"username": s.SERVICE_ACCOUNT_USER, "password": s.SERVICE_ACCOUNT_PASSWORD}, token="")
            self._token = data["access_token"]
            self._exp = time.time() + data.get("expires_in", 900)
            return self._token


service_token = ServiceToken()
