# Lab Service

Lab orders, results, reference ranges and critical values. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build lab` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,lab,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: CriticalLabValueDetected, LabResultReady
- Consumes: LabOrdered

## API
| Method | Path | Summary |
|---|---|---|
| GET | `/v1/lab/reference-ranges` | Reference Ranges |
| GET | `/v1/lab/orders` | List Orders |
| GET | `/v1/lab/orders/{order_id}` | Get Order |
| POST | `/v1/lab/orders/{order_id}/collect` | Collect |
| POST | `/v1/lab/orders/{order_id}/results` | Enter Results |
| GET | `/v1/lab/results` | Patient Results |
| GET | `/v1/lab/critical-alerts` | List Alerts |
| POST | `/v1/lab/critical-alerts/{alert_id}/sent` | Mark Sent |
| POST | `/v1/lab/critical-alerts/{alert_id}/ack` | Acknowledge |
| POST | `/v1/lab/orders/{order_id}/explanation` | Save Explanation Draft |
| POST | `/v1/lab/orders/{order_id}/explanation/release` | Release Explanation |
| GET | `/v1/lab/stats` | Stats |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
