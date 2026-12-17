"""Security tests (Phase 17): broken access control, token tampering, injection, rate limiting, forged-token burst (drill 4).

    python tests/security/security_tests.py --base http://localhost:8800
"""
import argparse
import base64
import json

import httpx

ap = argparse.ArgumentParser()
ap.add_argument("--base", default="http://localhost:8800")
B = ap.parse_args().base.rstrip("/") + "/api"
c = httpx.Client(timeout=30)
ok = True


def login(u):
    return c.post(B + "/v1/auth/login", json={"username": u, "password": "Passw0rd!"}).json()["access_token"]


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


pt = login("patient1")
H = {"Authorization": f"Bearer {pt}"}
check("patient A cannot read patient B (403)", c.get(B + "/v1/patients/P-1002", headers=H).status_code == 403)
check("patient cannot read another patient's lab results", c.get(B + "/v1/lab/results", params={"patient_id": "P-1002"}, headers=H).status_code == 403)
check("patient cannot list all patients", c.get(B + "/v1/patients", headers=H).status_code == 403)
check("patient cannot approve AI drafts", c.post(B + "/v1/approvals/AP-X/decision", json={"decision": "approve"}, headers=H).status_code == 403)
head, payload, sig = pt.split(".")
claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
claims["role"] = "administrator"
forged = ".".join([head, base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("="), sig])
check("tampered token (role changed) rejected", c.get(B + "/v1/users", headers={"Authorization": f"Bearer {forged}"}).status_code == 401)
check("SQL injection in search is harmless", c.get(B + "/v1/patients", params={"q": "' OR 1=1 --"}, headers={"Authorization": f"Bearer {login('reception1')}"}).json()["items"] == [])
check("oversized body rejected (413)", c.post(B + "/v1/chat", content=b"x" * 1_100_000, headers={**H, "content-type": "application/json"}).status_code == 413)
codes = [c.get(B + "/v1/patients", headers={"Authorization": "Bearer forged.token.value"}).status_code for _ in range(20)]
check("20 forged-token requests all return 401 (fires suspicious-access alert)", set(codes) == {401})
print("ALL PASS" if ok else "FAILURES")
