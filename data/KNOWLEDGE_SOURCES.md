# Knowledge-base source list (RAG)

All documents are **synthetic training material** written for this project (fictional hospital, simplified content).
They are not clinical guidance. Files live in `agents/rag/knowledge/` and are chunked by `##` section; each chunk keeps
its title and source for citations.

| File | Title | Used by | Content |
|---|---|---|---|
| hospital_faq.md | CityCare Hospital FAQ | Concierge | visiting hours, OPD timings, departments and blocks, booking/cancellation policy, what to bring, reports, insurance, parking, emergency |
| triage_protocol.md | CityCare OPD Triage Protocol | Triage | urgency levels, emergency red flags, vital-sign triggers, department mapping, disclaimer |
| drug_interactions.md | Drug Interaction Reference | Pharmacy Safety | 8 interaction pairs with severity, allergy cross-reactivity |
| dosage_reference.md | Adult Dose Range Reference | Pharmacy Safety | maximum daily doses, dose check rule, duplicate therapy |
| lab_reference.md | Lab Test Plain-Language Guide | Lab Results | what each test measures, how to read a report |
| tariff_and_claims.md | Tariff and Insurance Claim Rules | Billing | tariff, required claim documents, room-rent cap, policy limit, coding, explanation rules |

Public references that shaped the structure (not copied): general patient-leaflet style used by hospitals, typical
triage-level concepts (emergency/urgent/standard/routine) and publicly known major interaction classes
(anticoagulants with NSAIDs/macrolides, macrolides with statins). Replace with your organisation's approved content in a real system.
