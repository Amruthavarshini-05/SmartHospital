# 30-minute demo script

Open two browser windows on the gateway URL (one normal, one private) so you can switch personas quickly.
Keep Application Insights (Transaction search, Application map, Live Metrics) and the Workbooks open in other tabs.

| Time | What to show | Persona / tool |
|---|---|---|
| 0-3 | Architecture slide (README diagram), the 10 services + 7 agents, synthetic-data disclaimer | – |
| 3-7 | **Scenario 1**: "I need a skin doctor tomorrow morning" → two options → pick one → booked. Show the trace (gateway → orchestrator → concierge → MCP → appointment → outbox → Service Bus → notification) and `sh.appointments.booked{channel=agent}` | Diya (patient) |
| 7-12 | **Scenario 2**: reception registers a walk-in and checks in → nurse records vitals and gets a triage suggestion → doctor orders tests, prescribes warfarin + aspirin → pharmacist sees the interaction with its source, adjusts with a reason, dispenses → billing generates the invoice | Lakshmi, Priya, Dr. Rao, Nikhil, Rekha |
| 12-15 | **Scenario 3**: lab enters potassium 6.9 → doctor's alert badge within seconds → acknowledge → approve the drafted patient explanation (show the workflow resumed) → patient sees it | Suresh, Dr. Rao, Aarav |
| 15-18 | **Scenario 4**: admit, discharge, run the discharge chain → edit and approve the discharge summary → claim pre-check → billing officer approves submission | Priya, Dr. Rao, Rekha |
| 18-20 | Safety: patient types "crushing chest pain to my left arm" → emergency guidance + nurse escalation; "show P-1002's results" → refused | Aarav, Priya |
| 20-24 | The six dashboards with live data; Application map; one query from the pack | Admin / Azure portal |
| 24-29 | **Live fault**: drill 1 (deactivate lab revision) → alert email → dashboard 4 backlog → runbook steps → re-activate → backlog drains. Operations brief shows the impact | SRE view, Azure portal |
| 29-30 | Evaluation results (`agents/evaluation/report.md`), test report, what you would improve | – |

Tip: run `python tests/e2e/run_scenarios.py --base <url>` once before the demo to warm up every service and fill the dashboards.
