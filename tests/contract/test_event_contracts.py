"""Contract tests: every event the producers actually published (captured in the lite run's bus.db,
or the examples below) satisfies the consumer-driven schema in events/schemas."""
import json
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "events/schemas").glob("*.json")}
TYPES = {"string": str, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def check(env: dict) -> list[str]:
    errs = []
    schema = SCHEMAS.get(env.get("event_type"))
    if not schema:
        return [f"no schema for {env.get('event_type')}"]
    errs += [f"missing envelope field {f}" for f in schema["required"] if f not in env]
    data_schema = schema["properties"]["data"]
    errs += [f"missing data field {f}" for f in data_schema["required"] if f not in env.get("data", {})]
    for f, spec in data_schema["properties"].items():
        v = env.get("data", {}).get(f)
        if v is None:
            continue
        types = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        if not any(t == "null" or isinstance(v, TYPES[t]) for t in types):
            errs.append(f"{f} has type {type(v).__name__}")
    return errs


def test_all_topology_events_have_schemas():
    from common.topology import EVENT_TOPICS

    assert set(EVENT_TOPICS) == set(SCHEMAS)


def captured():
    db = ROOT / ".lite/bus.db"
    if not db.exists():
        return []
    rows = sqlite3.connect(db).execute("SELECT DISTINCT body FROM messages LIMIT 2000").fetchall()
    return [json.loads(r[0]) for r in rows]


@pytest.mark.parametrize("env", captured() or [pytest.param(None, marks=pytest.mark.skip("run scripts/run_lite.py + e2e first"))])
def test_published_events_match_contract(env):
    assert check(env) == []
