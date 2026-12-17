# Notification Service

Templates, reminders, mock SMS/email/in-app delivery with retries. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build notification` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,notification,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: none
- Consumes: AppointmentBooked, AppointmentCancelled, AppointmentRescheduled, CriticalLabValueDetected, InvoiceGenerated, LabResultReady, PatientAdmitted, PatientDischarged, PatientRegistered, PaymentReceived, StockBelowReorderLevel

## API
| Method | Path | Summary |
|---|---|---|
| POST | `/v1/notifications` | Create |
| GET | `/v1/notifications` | List Notifications |
| GET | `/v1/notifications/stats` | Stats |
| GET | `/v1/notifications/{notification_id}` | Get Notification |
| POST | `/v1/notifications/{notification_id}/read` | Mark Read |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
