"""Event catalogue with schemas (section 4.2/4.3). `python events/build_schemas.py` writes events/schemas/*.json.

The `required` fields are the consumer-driven contract: every field any consumer reads.
Producers may add fields (non-breaking); removing or renaming one needs a new event_version.
"""
import json
from pathlib import Path

S = {"type": "string"}
N = {"type": "number"}
B = {"type": "boolean"}
A = {"type": "array"}
CATALOGUE = {
    "PatientRegistered": ({"patient_id": S}, ["patient_id"]),
    "AppointmentBooked": ({"appointment_id": S, "patient_id": S, "doctor_id": S, "slot_id": S, "slot": S, "department_id": S, "channel": S},
                          ["appointment_id", "patient_id", "doctor_id", "slot_id", "slot"]),
    "AppointmentRescheduled": ({"appointment_id": S, "patient_id": S, "doctor_id": S, "slot_id": S, "old_slot_id": S, "slot": S},
                               ["appointment_id", "patient_id", "slot_id", "old_slot_id", "slot"]),
    "AppointmentCancelled": ({"appointment_id": S, "patient_id": S, "doctor_id": S, "slot_id": S, "slot": S,
                              "offered_to_patient_id": {"type": ["string", "null"]}}, ["appointment_id", "patient_id", "slot_id"]),
    "PatientCheckedIn": ({"appointment_id": S, "patient_id": S, "doctor_id": S, "department_id": S, "time": S},
                         ["appointment_id", "patient_id", "time"]),
    "LabOrdered": ({"order_id": S, "encounter_id": S, "patient_id": S, "doctor_id": {"type": ["string", "null"]}, "tests": A},
                   ["order_id", "encounter_id", "patient_id", "tests"]),
    "LabResultReady": ({"order_id": S, "patient_id": S, "doctor_id": {"type": ["string", "null"]}, "result_ref": S, "abnormal": B,
                        "critical": B, "tests": A}, ["order_id", "patient_id", "result_ref", "abnormal", "tests"]),
    "CriticalLabValueDetected": ({"order_id": S, "test": S, "patient_id": S, "doctor_id": {"type": ["string", "null"]}, "value_ref": S},
                                 ["order_id", "test", "value_ref"]),
    "PrescriptionIssued": ({"prescription_id": S, "encounter_id": S, "patient_id": S, "items": A}, ["prescription_id", "patient_id", "items"]),
    "MedicationDispensed": ({"prescription_id": S, "patient_id": S, "items": A}, ["prescription_id", "patient_id", "items"]),
    "StockBelowReorderLevel": ({"drug_id": S, "level": N, "reorder_level": N}, ["drug_id", "level"]),
    "EncounterClosed": ({"encounter_id": S, "patient_id": S, "doctor_id": {"type": ["string", "null"]}, "kind": S, "services": A},
                        ["encounter_id", "patient_id", "services"]),
    "PatientAdmitted": ({"admission_id": S, "patient_id": S, "bed_id": S, "ward_id": S}, ["admission_id", "patient_id", "bed_id"]),
    "PatientDischarged": ({"admission_id": S, "patient_id": S, "bed_id": S, "ward_id": S, "days": N}, ["admission_id", "patient_id", "days"]),
    "AdmissionCancelled": ({"admission_id": S, "patient_id": S}, ["admission_id", "patient_id"]),
    "InvoiceGenerated": ({"invoice_id": S, "patient_id": S, "amount": N, "type": S}, ["invoice_id", "patient_id", "amount"]),
    "PaymentReceived": ({"invoice_id": S, "patient_id": S, "amount": N}, ["invoice_id", "patient_id", "amount"]),
}
ENVELOPE_REQUIRED = ["event_id", "event_type", "event_version", "occurred_at", "producer", "correlation_id", "traceparent", "patient_ref", "data"]

if __name__ == "__main__":
    out = Path(__file__).parent / "schemas"
    out.mkdir(exist_ok=True)
    for name, (props, req) in CATALOGUE.items():
        schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": name, "type": "object",
                  "properties": {"event_type": {"const": name}, "event_version": {"const": 1}, "data": {"type": "object", "properties": props, "required": req}},
                  "required": ENVELOPE_REQUIRED}
        (out / f"{name}.json").write_text(json.dumps(schema, indent=2))
    print(f"wrote {len(CATALOGUE)} schemas")
