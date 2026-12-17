"""Envelope validation and idempotency helpers."""
import json

import pytest

from common.bus import PoisonMessage
from common.events import build_envelope, parse_envelope
from common.privacy import mask_text, patient_ref


def test_envelope_has_required_fields_and_no_names():
    env = build_envelope("PatientRegistered", {"patient_id": "P-1"}, "P-1")
    for k in ("event_id", "event_type", "event_version", "occurred_at", "producer", "correlation_id", "patient_ref", "data"):
        assert k in env
    assert env["patient_ref"].startswith("p_") and "P-1" not in env["patient_ref"]


def test_malformed_events_are_poison():
    with pytest.raises(PoisonMessage):
        parse_envelope("not json")
    with pytest.raises(PoisonMessage):
        parse_envelope(json.dumps({"event_type": "X"}))


def test_patient_ref_is_stable_and_masking():
    assert patient_ref("P-1001") == patient_ref("P-1001") != patient_ref("P-1002")
    assert "[phone]" in mask_text("call me on +91 98765 43210") and "[email]" in mask_text("a.b@example.com")
