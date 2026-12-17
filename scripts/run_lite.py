"""Run the whole platform WITHOUT Docker ("lite" mode): every service as a local process,
SQLite databases and the file-based SQLite message bus. Useful for quick demos and debugging.

    python scripts/run_lite.py            # starts everything, Ctrl+C to stop
    python scripts/run_lite.py --reset    # delete local data first

UI and API: http://localhost:8800
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".lite"
SERVICES = [
    # name, directory, port
    ("identity", "services/identity", 8101),
    ("patient", "services/patient", 8102),
    ("doctor", "services/doctor_staff", 8103),
    ("appointment", "services/appointment", 8104),
    ("emr", "services/emr", 8105),
    ("lab", "services/lab", 8106),
    ("pharmacy", "services/pharmacy", 8107),
    ("billing", "services/billing", 8108),
    ("bed", "services/bed_ward", 8109),
    ("notification", "services/notification", 8110),
    ("mcp", "agents", 8113),
    ("agents", "agents", 8112),
    ("orchestrator", "agents", 8111),
    ("gateway", "services/gateway", 8800),
]
MODULES = {"mcp": "mcp_servers.main:app", "agents": "host.main:app", "orchestrator": "orchestrator.main:app"}
SERVICE_NAMES = {"identity": "identity-service", "patient": "patient-service", "doctor": "doctor-service",
                 "appointment": "appointment-service", "emr": "emr-service", "lab": "lab-service",
                 "pharmacy": "pharmacy-service", "billing": "billing-service", "bed": "bed-service",
                 "notification": "notification-service", "mcp": "mcp-servers", "agents": "agents-service",
                 "orchestrator": "orchestrator", "gateway": "api-gateway"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--only", default="", help="comma-separated subset, e.g. identity,patient,gateway")
    args = ap.parse_args()
    if args.reset and DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(exist_ok=True)
    port = {n: p for n, _, p in SERVICES}
    url = lambda n: f"http://127.0.0.1:{port[n]}"  # noqa: E731
    base_env = os.environ.copy()
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip() and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                base_env.setdefault(k.strip(), v.strip())
    base_env.update({
        "BUS_BACKEND": "sqlite", "BUS_SQLITE_PATH": str(DATA / "bus.db"),
        "PYTHONPATH": os.pathsep.join([str(ROOT / "common"), str(ROOT / "agents")]),
        "JWT_PUBLIC_KEY_URL": url("identity") + "/v1/auth/jwks",
        "IDENTITY_URL": url("identity"), "PATIENT_URL": url("patient"), "DOCTOR_URL": url("doctor"),
        "APPOINTMENT_URL": url("appointment"), "EMR_URL": url("emr"), "LAB_URL": url("lab"),
        "PHARMACY_URL": url("pharmacy"), "BILLING_URL": url("billing"), "BED_URL": url("bed"),
        "NOTIFICATION_URL": url("notification"), "ORCHESTRATOR_URL": url("orchestrator"),
        "AGENTS_URL": url("agents"), "MCP_URL": url("mcp"), "STATIC_DIR": str(ROOT / "frontend" / "dist"),
        "INVOICE_DIR": str(DATA / "invoices"), "CRITICAL_ACK_TARGET_SEC": base_env.get("CRITICAL_ACK_TARGET_SEC", "300"),
        "APPLICATIONINSIGHTS_CONNECTION_STRING": "", "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        "GATEWAY_RATE_PER_MIN": base_env.get("GATEWAY_RATE_PER_MIN", "3000"),
    })
    only = set(filter(None, args.only.split(",")))
    procs = []
    for name, directory, p in SERVICES:
        if only and name not in only:
            continue
        env = base_env | {"SERVICE_NAME": SERVICE_NAMES[name], "DATABASE_URL": f"sqlite+aiosqlite:///{DATA / (name + '.db')}"}
        if name in ("agents",):
            env["SUBSCRIPTION_NAME"] = "agents-service"
        module = MODULES.get(name, "app.main:app")
        log = open(DATA / f"{name}.log", "w")
        procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", module, "--host", "127.0.0.1", "--port", str(p)],
                                      cwd=ROOT / directory, env=env, stdout=log, stderr=subprocess.STDOUT))
        time.sleep(0.6 if name != "identity" else 2.0)
        print(f"  started {name:13s} on :{p}  (log: .lite/{name}.log)")
    print("\nSmart Hospital (lite) running. UI/API: http://localhost:8800   Ctrl+C to stop")

    def stop(*_):
        for pr in procs:
            pr.terminate()
        sys.exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    while True:
        time.sleep(1)
        for pr in procs:
            if pr.poll() is not None:
                print(f"process exited with code {pr.returncode}: {pr.args[-5]}")
                procs.remove(pr)


if __name__ == "__main__":
    main()
