"""Operations Agent (AG-7). Daily operations brief and surge warnings. Parallel fan-out over the
operations MCP tools; every figure in the brief is linked to the query that produced it. L1: advisory only."""
from __future__ import annotations

import asyncio

from pydantic import BaseModel

from shared.base import AgentResult, BaseAgent
from shared.llm import llm_structured
from shared.textparse import numbers_grounded, numbers_in

SURGE = {"occupancy": 0.85, "ward_occupancy": 0.9, "waiting_now": 15, "avg_wait_min": 30, "lab_pending": 20}


class Bullet(BaseModel):
    text: str
    source: str


class Brief(BaseModel):
    headline: str
    bullets: list[Bullet]
    recommendations: list[str]


def build_facts(d: dict) -> list[dict]:
    facts = []
    occ, wt, st, lab, bill = d["occupancy"], d["waiting"], d["stock"], d["lab"], d["billing"]
    if occ:
        facts.append({"text": f"Bed occupancy {occ['overall_ratio'] * 100:.0f}% ({occ['occupied']} of {occ['total_beds']} beds)", "source": occ["source"]})
        for w, v in occ["wards"].items():
            facts.append({"text": f"{w} occupancy {v['ratio'] * 100:.0f}% ({v['occupied']}/{v['total']})", "source": occ["source"]})
    if wt:
        facts.append({"text": f"OPD appointments today {wt['booked_total']}, waiting now {wt['waiting_now']}, "
                              f"average wait {wt['avg_wait_min'] if wt['avg_wait_min'] is not None else 'n/a'} min, no-show rate {wt['no_show_rate'] * 100:.0f}%",
                      "source": wt["source"]})
        for ch, n in wt.get("by_channel", {}).items():
            facts.append({"text": f"Bookings via {ch}: {n}", "source": wt["source"]})
    if lab:
        facts.append({"text": f"Lab pending orders {lab['pending_orders']}, resulted in 24h {lab['resulted_24h']}, "
                              f"average turnaround {lab['avg_turnaround_min'] if lab['avg_turnaround_min'] is not None else 'n/a'} min",
                      "source": lab["source"]})
        late = lab.get("critical_alerts_24h", {}).get("late", 0)
        facts.append({"text": f"Critical lab alerts in 24h: {sum(lab.get('critical_alerts_24h', {}).values())} (late: {late})", "source": lab["source"]})
    if st:
        for s in st.get("low_stock", []):
            facts.append({"text": f"Low stock: {s['name']} at {s['stock']} (reorder level {s['reorder_level']})", "source": st["source"]})
    if bill:
        facts.append({"text": f"Invoices today {bill['invoices_today']}, billed INR {bill['billed_today']:,.2f}, collected INR {bill['collected_today']:,.2f}",
                      "source": bill["source"]})
    return facts


def surge_warnings(d: dict) -> list[str]:
    """Rule-based surge detection (unit-tested)."""
    out = []
    occ, wt, lab = d.get("occupancy") or {}, d.get("waiting") or {}, d.get("lab") or {}
    if occ.get("overall_ratio", 0) >= SURGE["occupancy"]:
        out.append(f"Overall bed occupancy is {occ['overall_ratio'] * 100:.0f}% (threshold {SURGE['occupancy'] * 100:.0f}%)")
    for w, v in occ.get("wards", {}).items():
        if v.get("ratio", 0) >= SURGE["ward_occupancy"]:
            out.append(f"{w} is {v['ratio'] * 100:.0f}% full")
    if wt.get("waiting_now", 0) >= SURGE["waiting_now"]:
        out.append(f"{wt['waiting_now']} patients waiting in OPD")
    if (wt.get("avg_wait_min") or 0) >= SURGE["avg_wait_min"]:
        out.append(f"Average OPD wait {wt['avg_wait_min']} min")
    if lab.get("pending_orders", 0) >= SURGE["lab_pending"]:
        out.append(f"{lab['pending_orders']} lab orders pending")
    if (lab.get("critical_alerts_24h") or {}).get("late"):
        out.append("At least one critical lab alert was acknowledged late")
    return out


class OperationsAgent(BaseAgent):
    name = "operations"
    title = "Operations Agent"
    description = "Daily operations brief and surge warnings; every figure traces to a metric or query."
    autonomy = "L1"
    skills = [{"id": "ops-brief", "name": "Daily operations brief", "description": "Occupancy, waits, no-shows, lab, stock",
               "tags": ["operations"]},
              {"id": "surge-warning", "name": "Surge warning", "description": "Threshold-based early warning", "tags": ["operations"]}]

    async def handle(self, task, args, caller, context):
        tok = caller.token
        names = ["get_occupancy", "get_waiting_times", "get_stock_alerts", "get_lab_stats", "get_billing_stats", "query_metrics"]
        results = await asyncio.gather(*(self.tool(n, {}, tok) for n in names), return_exceptions=True)  # parallel fan-out
        d = {k: (None if isinstance(r, Exception) else r) for k, r in zip(["occupancy", "waiting", "stock", "lab", "billing", "metrics"], results)}
        facts = build_facts(d)
        warnings = surge_warnings(d)
        mode = "llm"
        fact_text = "\n".join(f"- {f['text']} [source: {f['source']}]" for f in facts)
        brief = await llm_structured(self.name, "You write a concise hospital operations brief for administrators. Use ONLY the "
                                                "facts; every bullet must copy the source of the fact it uses. Recommendations "
                                                "must be operational (staffing, beds, reminders, stock), never clinical.",
                                     f"Facts:\n{fact_text}\nSurge warnings: {warnings or 'none'}", Brief)
        if brief is not None:
            allowed = set().union(*(numbers_in(f["text"]) for f in facts)) if facts else set()
            if not all(numbers_grounded(b.text, allowed) for b in brief.bullets):
                brief = None
        if brief is None:
            mode = "rules"
            recs = []
            if any("occupancy" in w or "full" in w for w in warnings):
                recs.append("Expedite planned discharges and prepare overflow beds")
            if any("waiting" in w or "wait" in w for w in warnings):
                recs.append("Open an additional OPD counter and send delay notifications")
            if d.get("stock") and d["stock"].get("low_stock"):
                recs.append("Raise purchase orders for low-stock drugs")
            if d.get("waiting") and d["waiting"].get("no_show_rate", 0) > 0.15:
                recs.append("Send extra reminders to reduce no-shows")
            brief = Brief(headline=("SURGE WARNING: " + warnings[0]) if warnings else "Operations normal",
                          bullets=[Bullet(**f) for f in facts], recommendations=recs or ["No action needed"])
        return AgentResult("ok", brief.headline, data={"brief": brief.model_dump(), "surge_warnings": warnings,
                                                       "raw": {k: v for k, v in d.items() if k != "metrics"},
                                                       "metrics": d.get("metrics")},
                           citations=sorted({b.source for b in brief.bullets}), mode=mode)


agent = OperationsAgent()
