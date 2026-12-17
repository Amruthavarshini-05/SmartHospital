# Pharmacy and Inventory Service

Verification, dispensing, stock and reorder levels. Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build pharmacy` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,pharmacy,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: MedicationDispensed, StockBelowReorderLevel
- Consumes: PrescriptionIssued

## API
| Method | Path | Summary |
|---|---|---|
| GET | `/v1/pharmacy/drugs` | Drugs |
| GET | `/v1/pharmacy/stock` | Stock |
| PUT | `/v1/pharmacy/stock/{drug_id}` | Restock |
| GET | `/v1/pharmacy/queue` | Queue |
| GET | `/v1/pharmacy/prescriptions/{rx_id}` | Get Rx |
| POST | `/v1/pharmacy/prescriptions/{rx_id}/safety-review` | Save Safety Review |
| POST | `/v1/pharmacy/prescriptions/{rx_id}/verify` | Verify |
| POST | `/v1/pharmacy/dispense` | Dispense |
| GET | `/v1/pharmacy/stats` | Stats |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
