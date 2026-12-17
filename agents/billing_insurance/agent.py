"""Billing and Insurance Agent (AG-6). Pre-checks claims against deterministic rules and explains
bills in plain language using ONLY invoice data (every number is validated against the invoice).
L2: claim submission needs the billing officer's approval.

Optional: when USE_FOUNDRY_BILLING_AGENT=true this agent delegates the explanation to the agent
hosted in Foundry Agent Service (agents/foundry) and applies the same validation.
"""
from __future__ import annotations

from collections import OrderedDict

from shared.base import AgentResult, BaseAgent
from shared.config import agent_settings
from shared.llm import llm_text
from shared.textparse import numbers_grounded, numbers_in

GROUPS = OrderedDict([("REG", "Registration"), ("CONSULT", "Consultation"), ("LAB", "Lab tests"), ("RX", "Medicines"),
                      ("BED", "Bed charges"), ("NURSING", "Nursing")])


def group_of(code: str) -> str:
    return GROUPS.get(code.split("-")[0], "Other")


def explain_invoice(inv: dict) -> str:
    """Deterministic bill explanation; totals reconcile with the invoice."""
    totals: dict[str, float] = {}
    for it in inv["items"]:
        g = group_of(it["code"])
        totals[g] = round(totals.get(g, 0) + it["qty"] * it["unit_price"], 2)
    lines = [f"Invoice {inv['id']} ({inv['type'].upper()}) explained:"]
    for g, amt in totals.items():
        n = sum(1 for it in inv["items"] if group_of(it["code"]) == g)
        lines.append(f"- {g}: INR {amt:,.2f} ({n} item{'s' if n > 1 else ''})")
    lines.append(f"Total: INR {inv['total']:,.2f}. Paid so far: INR {inv['paid']:,.2f}. Balance due: INR {inv['balance']:,.2f}.")
    return "\n".join(lines)


async def foundry_explain(inv: dict) -> str | None:
    s = agent_settings()
    if not (s.USE_FOUNDRY_BILLING_AGENT and s.FOUNDRY_PROJECT_ENDPOINT and s.FOUNDRY_AGENT_ID):
        return None
    try:
        from foundry.client import ask_foundry_agent

        return await ask_foundry_agent(f"Explain this invoice for the patient using only its numbers:\n{inv}")
    except Exception:  # noqa: BLE001
        return None


class BillingAgent(BaseAgent):
    name = "billing_insurance"
    title = "Billing and Insurance Agent"
    description = "Pre-checks insurance claims and explains bills using only invoice data."
    autonomy = "L2"
    patient_facing = True
    skills = [{"id": "claim-precheck", "name": "Claim pre-check", "description": "Missing documents, coding and limit issues",
               "tags": ["billing"]},
              {"id": "explain-bill", "name": "Explain a bill", "description": "Plain-language explanation that matches the invoice",
               "tags": ["billing"]}]

    async def handle(self, task, args, caller, context):
        tok = caller.token
        if task == "precheck":
            res = await self.tool("precheck_claim", {"invoice_id": args["invoice_id"], "documents": args.get("documents", []),
                                                     "insurance_id": args.get("insurance_id")}, tok)
            blockers = [f for f in res["findings"] if f["severity"] == "blocker"]
            warn = [f for f in res["findings"] if f["severity"] == "warning"]
            text = (f"Claim pre-check for {res['invoice_id']}: {len(blockers)} blocker(s), {len(warn)} warning(s).\n"
                    + "\n".join(f"- [{f['severity']}] {f['message']}" for f in res["findings"])) if res["findings"] else \
                f"Claim pre-check for {res['invoice_id']}: no issues found."
            if res["ready_to_submit"]:
                approval = {"kind": "claim_submission", "role": "billing_officer", "target_doctor_id": None,
                            "title": f"Submit claim {res['claim_id']} for invoice {res['invoice_id']}",
                            "summary": f"Pre-check passed ({len(warn)} warning(s)). Total INR {res['invoice_total']:,.2f}.",
                            "draft": text, "action": {"type": "submit_claim", "target_id": res["claim_id"]}}
                return AgentResult("needs_approval", text + "\nReady to submit: awaiting billing officer approval.",
                                   data=res, approval=approval, mode="rules")
            return AgentResult("ok", text, data=res, mode="rules")

        if task == "discharge_billing":
            inv = await self.tool("generate_invoice", {"patient_id": args["patient_id"], "type": "ipd",
                                                       "admission_id": args["admission_id"]}, tok)
            docs = ["itemised_bill", "id_proof", "insurance_card", "admission_note", "investigation_reports"]
            if args.get("discharge_summary_approved"):
                docs.append("discharge_summary")
            pre = await self.tool("precheck_claim", {"invoice_id": inv["id"], "documents": docs,
                                                     "insurance_id": args.get("insurance_id")}, tok)
            return AgentResult("ok", explain_invoice(inv) + "\n\nClaim pre-check: " +
                               ("; ".join(f["message"] for f in pre["findings"]) or "no issues"),
                               data={"invoice": inv, "precheck": pre}, mode="rules")

        # explain_bill (patients: their latest invoice; staff: a given invoice)
        invoice_id = args.get("invoice_id")
        if not invoice_id:
            invs = await self.tool("list_invoices", {}, tok)
            if not invs:
                return AgentResult("ok", "I couldn't find any bills for you yet.", mode="rules")
            invoice_id = invs[0]["id"]
        inv = await self.tool("get_invoice", {"invoice_id": invoice_id}, tok)
        base = explain_invoice(inv)
        allowed = numbers_in(base) | {str(round(i["qty"] * i["unit_price"], 2)) for i in inv["items"]}
        mode = "rules"
        candidate = await foundry_explain(inv)
        source_mode = "foundry" if candidate else "llm"
        if not candidate:
            candidate = await llm_text(self.name, "Rewrite this bill explanation in friendly plain English for a patient. Use ONLY "
                                                  "the numbers given, exactly as written. No new amounts. Max 120 words.", base)
        if candidate and numbers_grounded(candidate, allowed):
            base, mode = candidate.strip(), source_mode
        return AgentResult("ok", base, data={"invoice_id": inv["id"], "total": inv["total"], "balance": inv["balance"]}, mode=mode)


agent = BillingAgent()
