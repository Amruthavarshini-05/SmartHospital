# Billing and Insurance Service

Charges, invoices, payments, claim pre-check (mock insurer). Python 3.12, FastAPI, SQLAlchemy (async). Owns its own database; other services use its API or events.

## Run
- With the platform: `docker compose up --build billing` (see the root README).
- Alone, no Docker: `python scripts/run_lite.py --only identity,billing,gateway`
- API docs: `/docs` on the service, OpenAPI: [`openapi.json`](openapi.json)

## Standards (from `common/`)
`/health` liveness, `/ready` (database + message bus), versioned `/v1` API, consistent error format with `correlation_id`,
JWT validation and role checks in the service, structured JSON logs, OpenTelemetry traces and metrics, outbox for events,
idempotent consumers, `/v1/admin/failed-work` re-drive.

## Events
- Publishes: InvoiceGenerated, PaymentReceived
- Consumes: AdmissionCancelled, EncounterClosed, LabResultReady, MedicationDispensed, PatientAdmitted, PatientDischarged, PatientRegistered

## API
| Method | Path | Summary |
|---|---|---|
| GET | `/v1/charges` | Charges |
| POST | `/v1/invoices` | Generate Invoice |
| GET | `/v1/invoices` | List Invoices |
| GET | `/v1/invoices/{invoice_id}` | Get Invoice |
| GET | `/v1/invoices/{invoice_id}/pdf` | Invoice Pdf |
| POST | `/v1/payments` | Record Payment |
| POST | `/v1/claims/precheck` | Claim Precheck |
| POST | `/v1/claims/{claim_id}/submit` | Submit Claim |
| GET | `/v1/claims` | List Claims |
| GET | `/v1/billing/stats` | Stats |

## Configuration
`SERVICE_NAME`, `DATABASE_URL`, `BUS_BACKEND`, `RABBITMQ_URL` or `SERVICEBUS_CONNECTION_STRING`, `JWT_PUBLIC_KEY_URL`, `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT`, `PATIENT_REF_HMAC_KEY` (see Appendix B / `common/common/config.py`).
