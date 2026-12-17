# Error catalogue (section 7.9)

All API errors use one format: `{"error": {"code", "message", "details", "correlation_id"}}`. Codes are recorded on the
active span (`error.code`) and in logs (`error_code`), so the Failures view and query 7 group them.

| Code | HTTP | Example cause | Retry? | Alert? | Raised in |
|---|---|---|---|---|---|
| `DEP_TIMEOUT` | 504 | downstream call exceeded `HTTP_TIMEOUT_SECONDS` | yes, backoff (idempotent calls), circuit breaker | if sustained | `common/http.py` |
| `DEP_UNAVAILABLE` | 503 | downstream down, circuit open | yes, backoff | if sustained | `common/http.py`, gateway |
| `DB_ERROR` | 500 | connection failure | yes (pool pre-ping, retry at start-up) | if sustained | services |
| `DB_CONFLICT` | 409 | concurrent booking of the same slot, bed already taken, duplicate patient | no | no | appointment, bed, patient |
| `EVENT_PUBLISH_FAILED` | – | broker unavailable during outbox relay | yes, the row stays pending | yes | `common/events.py` |
| `EVENT_DEAD_LETTER` | – | poison message or consumer failing 5 times | replay after fix | yes | `common/events.py` |
| `AUTH_INVALID` | 401 | missing, expired, forged token | no | on spike | `common/auth.py`, gateway |
| `AUTH_FORBIDDEN` | 403 | role lacks permission, patient-scope violation | no | on spike (security) | `common/auth.py` |
| `VALIDATION_ERROR` | 422 | invalid input | no | no | FastAPI/pydantic, services |
| `INVALID_STATE` | 409 | e.g. check-in of a cancelled appointment | no | no | services |
| `SLOT_UNAVAILABLE` / `BED_UNAVAILABLE` / `OUT_OF_STOCK` | 409 | business rule | no | no | appointment, bed, pharmacy |
| `SAFETY_WARNING_UNRESOLVED` | 409 | pharmacist tried to approve with a major warning | no | no | pharmacy |
| `NOTHING_TO_BILL` | 422 | invoice requested with no unbilled charges | no | no | billing |
| `RATE_LIMITED` | 429 | client exceeded gateway rate limit | after a pause | on spike | gateway |
| `LLM_RATE_LIMIT` / `LLM_TIMEOUT` | – | Azure OpenAI 429 / slow response | yes (SDK retries 2), then rule-based fallback | if sustained | `agents/shared/llm.py` |
| `LLM_BUDGET` | – | daily token budget per agent reached | no (fallback) | yes | `agents/shared/llm.py` |
| `GUARDRAIL_BLOCKED` | 200 (status `blocked`) | safety rule stopped an output or action | no | on spike | `agents/shared/guardrails.py` |
| `APPROVAL_EXPIRED` | – | nobody decided within `APPROVAL_TIMEOUT_MIN` | escalate | if sustained | orchestrator |
| `CRITICAL_ALERT_LATE` | – | doctor did not acknowledge within target | escalate (page) | yes, Sev 1 | lab |
| `NOTIFICATION_FAILED` | – | mock provider failed 4 times | re-drive | if sustained | notification |
| `CONFIG_ERROR` | 500 | missing configuration or secret | no | yes (critical) | start-up |
| `INTERNAL_ERROR` | 500 | unhandled exception (stack trace in logs, no personal data) | no | via failure rate | `common/errors.py` |

## Cost controls
- Azure budget with alerts at 80 % and 100 % (create in Cost Management if your role allows; otherwise ask the trainer).
- `MAX_TOKENS_PER_REQUEST` (default 900) and `DAILY_TOKEN_BUDGET` per agent (default 300k), `token-budget` alert.
- Dashboard 5 "Tokens and estimated cost per agent per day"; review Log Analytics ingestion weekly.
- Minimum replicas 1 (0 for agents if you accept cold starts); delete everything after the demo with `teardown.ps1`.
