# Patient Service

Registration, demographics, consent and patient search. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build patient` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,patient,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: PatientRegistered
- Consumes: none

## API
| Method | Path | Summary |
|---|---|---|
| POST | `/v1/patients` | Register |
| GET | `/v1/patients` | Search |
| GET | `/v1/patients/stats` | Stats |
| GET | `/v1/patients/{patient_id}` | Get Patient |
| PUT | `/v1/patients/{patient_id}` | Update |
| GET | `/v1/patients/{patient_id}/contact` | Get Contact |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
