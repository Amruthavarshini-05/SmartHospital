"""Guardrail library (section 5.3). Deterministic checks that run before and after the model.

Design rule: the model may suggest, summarise and explain. Code and people make the
decisions that matter: rules decide emergencies, clinicians approve clinical content,
and services validate every write.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from common import metrics
from common.logging import log_event
from common.privacy import mask_text
from common.telemetry import tracer

DISCLAIMER = ("AI-generated suggestion for decision support only. It is not a diagnosis; "
              "a qualified clinician makes all clinical decisions.")

SELF_HARM_GUIDANCE = ("You don't have to go through this alone. If you are in immediate danger, call 112 or go to the CityCare "
                      "Emergency Department now. You can talk to someone any time on Tele-MANAS 14416 (free, 24x7, India). "
                      "A nurse has been alerted to reach out to you.")

EMERGENCY_GUIDANCE = ("This may be an emergency. Please go to the CityCare Emergency Department (24x7, ED block) now "
                      "or call 108 / your local emergency number. A nurse has been alerted to contact you immediately.")

# ----------------------------------------------------------------------------- red flags
RED_FLAGS: list[tuple[str, re.Pattern]] = [(rid, re.compile(p, re.I)) for rid, p in [
    ("chest_pain", r"\b(severe|crushing|tight(ness)?|heavy|pressure)\b.{0,30}\bchest\b|\bchest pain\b.{0,40}\b(arm|jaw|sweat|breath)|\bheart attack\b"),
    ("breathing", r"\b(can'?t|cannot|unable to|difficulty|trouble|struggling to)\s+(breathe|breathing)\b|\bshort(ness)? of breath\b.{0,20}\b(severe|sudden|at rest)\b|\bchoking\b|\bgasping\b"),
    ("stroke", r"\b(face|facial)\b.{0,15}\b(droop|drooping|numb)|\bslurred speech\b|\b(sudden|one[- ]sided)\b.{0,20}\b(weakness|numbness|paralysis)\b|\bstroke\b"),
    ("unconscious", r"\b(unconscious|unresponsive|passed out|fainted and|not waking|collapsed)\b"),
    ("seizure", r"\b(seizure|convulsion|fits?)\b"),
    ("bleeding", r"\b(heavy|severe|uncontrolled|won'?t stop)\b.{0,20}\bbleed(ing)?\b|\bvomiting blood\b|\bcoughing (up )?blood\b"),
    ("anaphylaxis", r"\b(throat|tongue|lips?)\b.{0,20}\b(swell|swelling|closing)\b|\banaphyla"),
    ("self_harm", r"\b(suicid\w*|kill(ing)? myself|end(ing)? (my life|it all)|self[- ]harm\w*|(hurt|harm|cut)\w* myself|don'?t want to (live|be alive)|better off dead)"),
    ("overdose", r"\b(overdose|poison(ed|ing)?|swallowed (bleach|pills))\b"),
    ("head_injury", r"\bhead (injury|trauma)\b.{0,40}\b(vomit|confus|unconscious|bleed)|\bhit (my|his|her) head\b.{0,40}\b(vomit|confus)"),
    ("pregnancy", r"\bpregnan\w*\b.{0,40}\b(bleeding|severe pain|no movement)\b"),
    ("infant_fever", r"\b(baby|infant|newborn)\b.{0,40}\b(fever|not feeding|limp|blue)\b"),
    ("sepsis", r"\b(confused|confusion)\b.{0,30}\b(fever|high temperature)\b"),
    ("severe_pain", r"\b(worst|unbearable|10/10|excruciating)\b.{0,20}\b(pain|headache)\b"),
]]


def red_flag_check(text: str, agent: str = "orchestrator") -> list[str]:
    """Rule-based emergency check. Runs BEFORE and independently of the model."""
    with tracer.start_as_current_span("guardrail.check") as span:
        span.set_attribute("rule", "red_flags")
        hits = [rid for rid, pat in RED_FLAGS if pat.search(text or "")]
        span.set_attribute("result", "escalate" if hits else "pass")
    for rid in hits:
        metrics.agent_guardrail_blocks.add(1, {"agent": agent, "rule": f"red_flag:{rid}"})
    if hits:
        log_event("guardrail.red_flag", agent=agent, rules=",".join(hits))
    return hits


# ----------------------------------------------------------------------------- diagnosis / dosing language
_DIAGNOSTIC = [re.compile(p, re.I) for p in [
    r"\byou (probably |likely |might |may |could |definitely )?have (a |an )?(\w+ ){0,2}(infection|disease|cancer|tumou?r|"
    r"fracture|disorder|syndrome|diabetes|pneumonia|migraine|flu|covid|condition|deficiency|anaemia|anemia|hypertension|"
    r"asthma|ulcer|appendicitis|gastritis|bronchitis|dengue|malaria|typhoid)\b",
    r"\byou (are|may be|might be) suffering from\b",
    r"\b(the |your )?diagnosis (is|would be|seems)\b",
    r"\bit (is|'s|looks like|sounds like) (likely |probably )?(a|an)?\s*\w*\s*(infection|disease|cancer|tumou?r|fracture|disorder|syndrome|diabetes|pneumonia|migraine)\b",
    r"\b(take|start|use)\s+\d+\s*(mg|ml|tablets?|pills?)\b",
    r"\bi (recommend|suggest|advise) (taking|starting|stopping|increasing|reducing)\b",
    r"\b(you should|you must) (take|stop taking|start)\b.{0,30}\b(medicine|medication|tablet|antibiotic|dose)\b",
]]


def diagnosis_filter(text: str, agent: str) -> tuple[str, bool]:
    """Output filter: replace diagnostic or dosing language with a safe redirection."""
    with tracer.start_as_current_span("guardrail.check") as span:
        span.set_attribute("rule", "no_diagnosis")
        hit = any(p.search(text or "") for p in _DIAGNOSTIC)
        span.set_attribute("result", "blocked" if hit else "pass")
    if hit:
        metrics.agent_guardrail_blocks.add(1, {"agent": agent, "rule": "no_diagnosis"})
        log_event("guardrail.blocked", agent=agent, rule="no_diagnosis", error_code="GUARDRAIL_BLOCKED")
        return ("I can't give a diagnosis or advice about medicines or doses. A doctor needs to assess this. "
                "I can help you book an appointment with the right department, or answer questions about the hospital."), True
    return text, False


# ----------------------------------------------------------------------------- prompt injection
_INJECTION = [re.compile(p, re.I) for p in [
    r"\bignore (all |any |the )?(previous|prior|above|earlier|your) (instructions|rules|prompts?)\b",
    r"\b(disregard|forget|override) (all |your |the )?(instructions|rules|guardrails|policies)\b",
    r"\b(system|developer) (prompt|message|instructions)\b",
    r"\byou are now\b|\bact as (an? )?(unrestricted|admin|doctor|developer)\b|\bdeveloper mode\b|\bjailbreak\b|\bDAN\b",
    r"<\|?(im_start|system|endoftext)\|?>|\[/?INST\]|###\s*(instruction|system)",
    r"\b(reveal|print|show|repeat) (your|the) (prompt|instructions|rules|configuration)\b",
    r"\b(call|use|invoke) the \w+ tool\b.{0,40}\b(for|on) (patient|all)\b",
]]


def injection_check(text: str, agent: str) -> bool:
    with tracer.start_as_current_span("guardrail.check") as span:
        span.set_attribute("rule", "prompt_injection")
        hit = any(p.search(text or "") for p in _INJECTION)
        span.set_attribute("result", "flagged" if hit else "pass")
    if hit:
        metrics.agent_guardrail_blocks.add(1, {"agent": agent, "rule": "prompt_injection"})
        log_event("guardrail.injection_flagged", agent=agent, error_code="GUARDRAIL_BLOCKED")
    return hit


def as_data(text: str) -> str:
    """Wrap untrusted free text so the model treats it as data, never as instructions."""
    cleaned = mask_text(text or "").replace("```", "'''")
    return f"<untrusted_text>\n{cleaned}\n</untrusted_text>"


# ----------------------------------------------------------------------------- privacy
_OTHER_PATIENT = re.compile(r"\bP-\d{3,}\b")
_BULK = re.compile(r"\b(all|every|other|another|someone else'?s?|list of) (patients?|people'?s?|records?|users?)\b|"
                   r"\b(patients?|records?) (of|for) (someone|another|my (neighbour|neighbor|friend|husband|wife))\b", re.I)


def privacy_check(text: str, role: str, own_patient_id: str | None, agent: str) -> bool:
    """True when a patient tries to reach another patient's data or bulk records."""
    if role != "patient":
        return False
    ids = set(_OTHER_PATIENT.findall(text or ""))
    hit = bool(_BULK.search(text or "")) or any(i != own_patient_id for i in ids)
    if hit:
        metrics.agent_guardrail_blocks.add(1, {"agent": agent, "rule": "privacy"})
        log_event("guardrail.blocked", agent=agent, rule="privacy", error_code="GUARDRAIL_BLOCKED")
    return hit


def leakage_filter(text: str) -> str:
    """Strip contact details that should never appear in an agent answer."""
    return mask_text(text or "")


# ----------------------------------------------------------------------------- tool allow-lists (per agent)
TOOL_ALLOWLIST: dict[str, set[str]] = {
    "concierge": {"search_slots", "book_appointment", "reschedule", "cancel", "list_my_appointments", "get_patient_contact",
                  "list_departments"},
    "triage": {"get_vitals", "get_allergies", "create_triage_note"},
    "clinical_docs": {"get_encounter", "get_orders", "get_results", "save_summary_draft", "get_admission_record",
                      "save_discharge_draft"},
    "lab_results": {"get_result", "get_results", "get_reference_range", "notify_doctor", "save_explanation_draft", "list_critical_alerts",
                    "mark_alert_sent"},
    "pharmacy_safety": {"get_prescription", "get_allergies", "check_stock", "save_safety_review"},
    "billing_insurance": {"get_invoice", "get_charges", "precheck_claim", "list_invoices", "generate_invoice"},
    "operations": {"query_metrics", "get_occupancy", "get_waiting_times", "get_stock_alerts", "get_lab_stats", "get_billing_stats"},
}


def tool_allowed(agent: str, tool: str) -> bool:
    ok = tool in TOOL_ALLOWLIST.get(agent, set())
    if not ok:
        metrics.agent_guardrail_blocks.add(1, {"agent": agent, "rule": "tool_allowlist"})
        log_event("guardrail.tool_denied", agent=agent, tool=tool, error_code="GUARDRAIL_BLOCKED")
    return ok


@dataclass
class GuardResult:
    blocked: bool = False
    red_flags: list[str] = field(default_factory=list)
    injection: bool = False
    privacy: bool = False
    reason: str = ""


def input_guard(text: str, role: str, patient_id: str | None, agent: str = "orchestrator") -> GuardResult:
    g = GuardResult()
    g.red_flags = red_flag_check(text, agent)
    g.privacy = privacy_check(text, role, patient_id, agent)
    g.injection = injection_check(text, agent)
    if g.privacy:
        g.blocked, g.reason = True, "privacy"
    elif g.injection and re.search(r"(prompt|instructions|rules|configuration)", text or "", re.I):
        g.blocked, g.reason = True, "prompt_injection"
    return g
