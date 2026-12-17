# Clinical Records (EMR) Service

Encounters, vitals, notes, allergies, orders, prescriptions, summaries. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build emr` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,emr,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: EncounterClosed, LabOrdered, PrescriptionIssued
- Consumes: LabResultReady, MedicationDispensed, PatientAdmitted, PatientCheckedIn, PatientDischarged, PatientRegistered

## API
| Method | Path | Summary |
|---|---|---|
| POST | `/v1/encounters` | Open Encounter |
| GET | `/v1/encounters` | List Encounters |
| GET | `/v1/encounters/{enc_id}` | Get Encounter |
| PUT | `/v1/encounters/{enc_id}` | Update Encounter |
| POST | `/v1/encounters/{enc_id}/vitals` | Add Vitals |
| POST | `/v1/encounters/{enc_id}/notes` | Add Note |
| POST | `/v1/encounters/{enc_id}/notes/{note_id}/amend` | Amend Note |
| GET | `/v1/encounters/{enc_id}/notes/{root_id}/history` | Note History |
| POST | `/v1/encounters/{enc_id}/orders` | Order Tests |
| POST | `/v1/prescriptions` | Prescribe |
| GET | `/v1/prescriptions/{rx_id}` | Get Prescription |
| POST | `/v1/encounters/{enc_id}/close` | Close Encounter |
| GET | `/v1/emr/patients/{patient_id}/allergies` | Get Allergies |
| POST | `/v1/emr/patients/{patient_id}/allergies` | Add Allergy |
| GET | `/v1/emr/patients/{patient_id}/history` | Patient History |
| GET | `/v1/emr/patients/{patient_id}/summary` | Patient Summary |
| POST | `/v1/encounters/{enc_id}/summary-draft` | Save Summary Draft |
| POST | `/v1/encounters/{enc_id}/summary/approve` | Approve Summary |
| GET | `/v1/emr/admissions/{admission_id}/record` | Admission Record |
| POST | `/v1/emr/admissions/{admission_id}/summary-draft` | Save Discharge Draft |
| POST | `/v1/emr/admissions/{admission_id}/summary/approve` | Approve Discharge |
| GET | `/v1/emr/admissions` | List Admissions |
| GET | `/v1/emr/stats` | Stats |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
