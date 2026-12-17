import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "agents"), str(ROOT)]
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("BUS_BACKEND", "sqlite")
os.environ.setdefault("PATIENT_REF_HMAC_KEY", "test-key")


def load_service(name: str, rel: str):
    """Import a service module by path without starting it."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"svc_{name}", ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod
