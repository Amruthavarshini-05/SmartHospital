# Appointment Service

Booking, rescheduling, cancellation, check-in and waiting list. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build appointment` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,appointment,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: AppointmentBooked, AppointmentCancelled, AppointmentRescheduled, PatientCheckedIn
- Consumes: none

## API
| Method | Path | Summary |
|---|---|---|
| GET | `/v1/appointments/search` | Search Free Slots |
| POST | `/v1/appointments` | Book |
| GET | `/v1/appointments` | List Appointments |
| GET | `/v1/appointments/stats` | Stats |
| GET | `/v1/appointments/{appt_id}` | Get Appointment |
| PUT | `/v1/appointments/{appt_id}` | Reschedule |
| POST | `/v1/appointments/{appt_id}/cancel` | Cancel |
| POST | `/v1/appointments/{appt_id}/checkin` | Checkin |
| POST | `/v1/appointments/{appt_id}/start` | Start Consultation |
| POST | `/v1/appointments/{appt_id}/complete` | Complete |
| POST | `/v1/appointments/{appt_id}/noshow` | No Show |
| GET | `/v1/waitlist` | List Waitlist |
| POST | `/v1/waitlist` | Join Waitlist |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
