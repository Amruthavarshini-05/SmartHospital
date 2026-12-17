"""Pharmacy Safety Agent (AG-5). Checks interactions, allergies, dose ranges and stock.
Deterministic checks against the knowledge base produce the warnings, each citing its source;
the model only phrases the summary. L1: the pharmacist approves or overrides with a reason."""
from __future__ import annotations

from itertools import combinations

from shared.base import AgentResult, BaseAgent
from shared.llm import llm_text

SRC_INTERACTIONS = "Drug Interaction Reference"
SRC_DOSE = "Adult Dose Range Reference"

# (keyword A, keyword B) -> (severity, section in drug_interactions.md, message)
INTERACTIONS = {
    ("warfarin", "aspirin"): ("major", "Warfarin and aspirin", "Increased risk of serious bleeding; use together only if intended, with INR monitoring."),
    ("warfarin", "ibuprofen"): ("major", "Warfarin and NSAIDs (ibuprofen)", "NSAIDs increase bleeding risk with warfarin; prefer paracetamol unless the prescriber decides otherwise."),
    ("warfarin", "clarithromycin"): ("major", "Warfarin and clarithromycin or azithromycin", "Clarithromycin can raise the INR; monitor closely."),
    ("warfarin", "azithromycin"): ("moderate", "Warfarin and clarithromycin or azithromycin", "Azithromycin can raise the INR; monitor."),
    ("warfarin", "co-trimoxazole"): ("major", "Warfarin and co-trimoxazole", "Co-trimoxazole markedly increases the warfarin effect."),
    ("clarithromycin", "atorvastatin"): ("major", "Clarithromycin and atorvastatin", "Raised statin levels and risk of myopathy; consider pausing the statin."),
    ("clarithromycin", "amlodipine"): ("moderate", "Clarithromycin and amlodipine", "May increase amlodipine levels (low BP, swelling)."),
    ("ibuprofen", "aspirin"): ("moderate", "Ibuprofen and aspirin", "Ibuprofen may reduce aspirin's cardioprotection and increases GI bleeding risk."),
}


def check_prescription(items: list[dict], allergies: list[dict], stock: dict[str, dict]) -> list[dict]:
    """Pure function (unit-tested): returns warnings with sources."""
    warnings = []
    names = {it["drug_id"]: it["drug_name"].lower() for it in items}
    allergy_subs = {a["substance"].lower() for a in allergies}
    # allergies (cross-reactivity class from the formulary)
    for it in items:
        info = stock.get(it["drug_id"], {})
        cls = (info.get("allergy_class") or "").lower()
        if cls and cls in allergy_subs:
            warnings.append({"type": "allergy", "severity": "contraindicated", "drugs": [it["drug_name"]],
                             "message": f"Patient has a recorded {info['allergy_class']} allergy; {it['drug_name']} belongs to this class.",
                             "source": f"{SRC_INTERACTIONS} - Allergy cross-reactivity"})
    # pairwise interactions
    for a, b in combinations(items, 2):
        na, nb = names[a["drug_id"]], names[b["drug_id"]]
        for (k1, k2), (sev, section, msg) in INTERACTIONS.items():
            if (k1 in na and k2 in nb) or (k2 in na and k1 in nb):
                warnings.append({"type": "interaction", "severity": sev, "drugs": [a["drug_name"], b["drug_name"]],
                                 "message": msg, "source": f"{SRC_INTERACTIONS} - {section}"})
    # duplicate therapy (same category)
    cats: dict[str, list[str]] = {}
    for it in items:
        c = stock.get(it["drug_id"], {}).get("category")
        if c:
            cats.setdefault(c, []).append(it["drug_name"])
    for c, ds in cats.items():
        if len(ds) > 1:
            warnings.append({"type": "duplicate", "severity": "moderate", "drugs": ds,
                             "message": f"Two drugs from the same class ({c}).", "source": f"{SRC_DOSE} - Duplicate therapy"})
    # dose range and stock
    for it in items:
        info = stock.get(it["drug_id"], {})
        maxd = info.get("max_daily_dose_mg") or 0
        daily = float(it["dose_mg"]) * int(it["frequency_per_day"])
        if maxd and daily > maxd:
            warnings.append({"type": "dose", "severity": "major", "drugs": [it["drug_name"]],
                             "message": f"Daily dose {daily:g} mg exceeds the maximum {maxd:g} mg/day.",
                             "source": f"{SRC_DOSE} - Maximum adult daily doses"})
        qty = int(it.get("quantity") or 1)
        if info and info.get("stock", 0) < qty:
            warnings.append({"type": "stock", "severity": "info", "drugs": [it["drug_name"]],
                             "message": f"Only {info.get('stock', 0)} in stock; {qty} needed.", "source": "Pharmacy stock"})
    return warnings


class PharmacySafetyAgent(BaseAgent):
    name = "pharmacy_safety"
    title = "Pharmacy Safety Agent"
    description = "Checks prescriptions for interactions, allergy conflicts, dose limits and stock, citing sources."
    autonomy = "L1"
    skills = [{"id": "rx-safety-review", "name": "Prescription safety review",
               "description": "Interaction, allergy, dose and stock warnings with sources", "tags": ["pharmacy", "safety"]}]

    async def handle(self, task, args, caller, context):
        tok = caller.token
        rx = await self.tool("get_prescription", {"rx_id": args["rx_id"]}, tok)
        allergies = await self.tool("get_allergies", {"patient_id": rx["patient_id"]}, tok)
        stock_rows = await self.tool("check_stock", {"drug_ids": [i["drug_id"] for i in rx["items"]]}, tok)
        stock = {r["id"]: r for r in stock_rows}
        warnings = check_prescription(rx["items"], allergies, stock)
        serious = [w for w in warnings if w["severity"] in ("major", "contraindicated")]
        base = (f"{len(warnings)} warning(s), {len(serious)} serious. " +
                " ".join(f"[{w['severity'].upper()}] {w['message']}" for w in warnings)) if warnings else "No interaction, allergy, dose or stock issues found."
        mode = "rules"
        if warnings:
            s = await llm_text(self.name, "Summarise these pharmacy warnings for a pharmacist in 2 sentences. Do not add new "
                                          "warnings or advice beyond what is listed.", base)
            if s:
                base, mode = s.strip(), "llm"
        await self.tool("save_safety_review", {"rx_id": rx["rx_id"], "warnings": warnings, "summary": base[:1200]}, tok)
        return AgentResult("ok", base, data={"warnings": warnings, "serious": len(serious), "rx_id": rx["rx_id"]},
                           citations=sorted({w["source"] for w in warnings}), mode=mode)


agent = PharmacySafetyAgent()
