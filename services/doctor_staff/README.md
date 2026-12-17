# Doctor and Staff Service

Departments, doctors, schedules and slots. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build doctor` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,doctor,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: none
- Consumes: AppointmentBooked, AppointmentCancelled, AppointmentRescheduled

## API
| Method | Path | Summary |
|---|---|---|
| GET | `/v1/departments` | Departments |
| GET | `/v1/doctors` | Doctors |
| GET | `/v1/doctors/{doctor_id}` | Doctor |
| GET | `/v1/doctors/{doctor_id}/slots` | Doctor Slots |
| GET | `/v1/slots` | List Slots |
| POST | `/v1/slots` | Create Slot |
| GET | `/v1/slots/{slot_id}` | Get Slot |
| PUT | `/v1/slots/{slot_id}/block` | Block Slot |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
