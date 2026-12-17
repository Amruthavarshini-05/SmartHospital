# Bed and Ward Service

Wards, beds, admission, transfer, discharge and occupancy. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build bed` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,bed,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: AdmissionCancelled, PatientAdmitted, PatientDischarged
- Consumes: none

## API
| Method | Path | Summary |
|---|---|---|
| GET | `/v1/wards` | Wards |
| GET | `/v1/beds` | Beds |
| PUT | `/v1/beds/{bed_id}` | Set Bed Status |
| POST | `/v1/admissions` | Admit |
| GET | `/v1/admissions` | List Admissions |
| POST | `/v1/admissions/{adm_id}/transfer` | Transfer |
| POST | `/v1/admissions/{adm_id}/discharge` | Discharge |
| POST | `/v1/admissions/{adm_id}/cancel` | Cancel |
| GET | `/v1/admissions/{adm_id}` | Get Admission |
| GET | `/v1/occupancy` | Occupancy |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
