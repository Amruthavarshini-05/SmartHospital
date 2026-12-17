"""Event catalogue and messaging topology (section 4.2).

One topic per producing domain; one subscription per consuming service.
`python -m common.topology` prints JSON used by the Azure deploy script to
create Service Bus topics and subscriptions.
"""
from __future__ import annotations

import json

EVENT_TOPICS: dict[str, str] = {
    "PatientRegistered": "patient-events",
    "AppointmentBooked": "appointment-events",
    "AppointmentRescheduled": "appointment-events",
    "AppointmentCancelled": "appointment-events",
    "PatientCheckedIn": "appointment-events",
    "LabOrdered": "emr-events",
    "PrescriptionIssued": "emr-events",
    "EncounterClosed": "emr-events",
    "LabResultReady": "lab-events",
    "CriticalLabValueDetected": "lab-events",
    "MedicationDispensed": "pharmacy-events",
    "StockBelowReorderLevel": "pharmacy-events",
    "PatientAdmitted": "bed-events",
    "PatientDischarged": "bed-events",
    "AdmissionCancelled": "bed-events",
    "InvoiceGenerated": "billing-events",
    "PaymentReceived": "billing-events",
}

# consumer service -> topics it subscribes to
SUBSCRIPTIONS: dict[str, list[str]] = {
    "billing-service": ["patient-events", "emr-events", "lab-events", "pharmacy-events", "bed-events"],
    "emr-service": ["patient-events", "appointment-events", "lab-events", "pharmacy-events", "bed-events"],
    "notification-service": ["patient-events", "appointment-events", "lab-events", "pharmacy-events",
                             "bed-events", "billing-events"],
    "doctor-service": ["appointment-events"],
    "lab-service": ["emr-events"],
    "pharmacy-service": ["emr-events"],
    "agents-service": ["lab-events", "emr-events"],
}

TOPICS = sorted(set(EVENT_TOPICS.values()))


def topic_for(event_type: str) -> str:
    return EVENT_TOPICS[event_type]


if __name__ == "__main__":
    print(json.dumps({"topics": TOPICS, "subscriptions": SUBSCRIPTIONS, "events": EVENT_TOPICS}, indent=2))
