"""Synthetic data plan (Phase 1, step 5). Fixed seed, fully fictional.

Every service seeds its own tables from these shared lists so identifiers line
up across databases (for example patient P-1001 exists in Patient, has user
`patient1` in Identity, and allergies in EMR) without any cross-service joins.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

SEED = 20261217

DEPARTMENTS = [
    ("DEP-GEN", "General Medicine", "Block A"),
    ("DEP-DERM", "Dermatology", "Block B"),
    ("DEP-CARD", "Cardiology", "Block A"),
    ("DEP-ORTH", "Orthopaedics", "Block C"),
    ("DEP-PED", "Paediatrics", "Block D"),
    ("DEP-ENT", "ENT", "Block B"),
    ("DEP-NEURO", "Neurology", "Block C"),
    ("DEP-EMR", "Emergency", "ED"),
]

DOCTORS = [
    ("D-11", "Dr. Ananya Rao", "DEP-GEN", "General Physician", 500),
    ("D-12", "Dr. Vikram Shetty", "DEP-GEN", "General Physician", 500),
    ("D-17", "Dr. Meera Iyer", "DEP-DERM", "Dermatologist", 700),
    ("D-18", "Dr. Karthik Nair", "DEP-DERM", "Dermatologist", 700),
    ("D-21", "Dr. Farah Khan", "DEP-CARD", "Cardiologist", 900),
    ("D-31", "Dr. Rohan Mehta", "DEP-ORTH", "Orthopaedic Surgeon", 800),
    ("D-41", "Dr. Sneha Pillai", "DEP-PED", "Paediatrician", 600),
    ("D-51", "Dr. Arjun Das", "DEP-ENT", "ENT Specialist", 600),
    ("D-61", "Dr. Kavya Reddy", "DEP-NEURO", "Neurologist", 900),
    ("D-71", "Dr. Sameer Joshi", "DEP-EMR", "Emergency Physician", 1000),
]

_FIRST = ["Aarav", "Diya", "Ishaan", "Kiara", "Vihaan", "Anika", "Reyansh", "Saanvi", "Kabir", "Myra",
          "Advait", "Navya", "Arnav", "Tara", "Dhruv", "Riya", "Yash", "Pari", "Neel", "Zara"]
_LAST = ["Sharma", "Verma", "Kulkarni", "Menon", "Bose", "Gupta", "Patil", "Chatterjee", "Naidu", "Fernandes"]


def patients(n: int = 40) -> list[dict]:
    rnd = random.Random(SEED)
    out = []
    for i in range(n):
        first, last = rnd.choice(_FIRST), rnd.choice(_LAST)
        dob = date(1950, 1, 1) + timedelta(days=rnd.randint(0, 25000))
        out.append({
            "id": f"P-{1001 + i}", "first_name": first, "last_name": last, "dob": dob.isoformat(),
            "gender": rnd.choice(["female", "male"]), "phone": f"+91 9{rnd.randint(100000000, 999999999)}",
            "email": f"{first.lower()}.{last.lower()}{i}@example.test", "address": f"{rnd.randint(1, 200)} MG Road, Bengaluru",
            "insurance_id": f"INS-{rnd.randint(100000, 999999)}" if i % 3 != 2 else None,
        })
    return out


# EMR allergies for some synthetic patients (substance, reaction, severity)
ALLERGIES = {
    "P-1001": [("Penicillin", "rash", "moderate")],
    "P-1002": [("Sulfonamides", "hives", "mild")],
    "P-1004": [("NSAIDs", "bronchospasm", "severe")],
}

# Drug catalogue: id, name, category, unit price, stock, reorder level, max daily dose mg, allergy class
DRUGS = [
    ("DRG-001", "Paracetamol 500mg", "analgesic", 2.0, 2000, 300, 4000, None),
    ("DRG-002", "Ibuprofen 400mg", "nsaid", 3.0, 800, 200, 2400, "NSAIDs"),
    ("DRG-003", "Amoxicillin 500mg", "antibiotic", 8.0, 600, 150, 3000, "Penicillin"),
    ("DRG-004", "Azithromycin 500mg", "antibiotic", 25.0, 300, 80, 500, None),
    ("DRG-005", "Warfarin 5mg", "anticoagulant", 6.0, 150, 60, 10, None),
    ("DRG-006", "Aspirin 75mg", "nsaid", 1.5, 900, 200, 4000, "NSAIDs"),
    ("DRG-007", "Metformin 500mg", "antidiabetic", 2.5, 1500, 300, 2550, None),
    ("DRG-008", "Atorvastatin 20mg", "statin", 7.0, 700, 150, 80, None),
    ("DRG-009", "Clarithromycin 500mg", "antibiotic", 30.0, 120, 60, 1000, None),
    ("DRG-010", "Cetirizine 10mg", "antihistamine", 1.0, 1000, 200, 10, None),
    ("DRG-011", "Co-trimoxazole 960mg", "antibiotic", 4.0, 90, 100, 1920, "Sulfonamides"),
    ("DRG-012", "Omeprazole 20mg", "ppi", 3.5, 1100, 200, 40, None),
    ("DRG-013", "Amlodipine 5mg", "antihypertensive", 2.0, 900, 200, 10, None),
    ("DRG-014", "Hydrocortisone cream 1%", "topical steroid", 45.0, 60, 40, 0, None),
]

# Lab tests: code, name, unit, low, high, critical_low, critical_high, price, group
LAB_TESTS = [
    ("HB", "Haemoglobin", "g/dL", 12.0, 17.0, 7.0, 20.0, 150, "haematology"),
    ("WBC", "White cell count", "10^9/L", 4.0, 11.0, 2.0, 30.0, 150, "haematology"),
    ("PLT", "Platelets", "10^9/L", 150, 410, 50, 1000, 150, "haematology"),
    ("GLU", "Fasting glucose", "mg/dL", 70, 100, 40, 450, 120, "biochemistry"),
    ("K", "Potassium", "mmol/L", 3.5, 5.1, 2.5, 6.5, 200, "biochemistry"),
    ("NA", "Sodium", "mmol/L", 135, 145, 120, 160, 200, "biochemistry"),
    ("CREA", "Creatinine", "mg/dL", 0.6, 1.3, 0.2, 5.0, 220, "biochemistry"),
    ("ALT", "ALT (liver)", "U/L", 7, 56, 0, 1000, 250, "biochemistry"),
    ("TSH", "TSH", "mIU/L", 0.4, 4.0, 0.01, 50, 400, "endocrine"),
    ("HBA1C", "HbA1c", "%", 4.0, 5.6, 2.0, 15.0, 450, "endocrine"),
    ("TROP", "Troponin I", "ng/mL", 0.0, 0.04, -1, 0.4, 900, "cardiac"),
]

WARDS = [
    ("W-GEN-A", "General Ward A", "general", 12, 2500),
    ("W-GEN-B", "General Ward B", "general", 12, 2500),
    ("W-ICU", "Intensive Care", "icu", 6, 12000),
    ("W-PED", "Paediatric Ward", "paediatric", 8, 3000),
    ("W-PVT", "Private Rooms", "private", 6, 6000),
]

# Personas: username, display name, role, patient_id, doctor_id. Password for all demo users: Passw0rd!
USERS = [
    ("patient1", "Aarav (patient)", "patient", "P-1001", None),
    ("patient2", "Diya (patient)", "patient", "P-1002", None),
    ("patient3", "Ishaan (patient)", "patient", "P-1003", None),
    ("reception1", "Lakshmi (reception)", "receptionist", None, None),
    ("doctor1", "Dr. Ananya Rao", "doctor", None, "D-11"),
    ("doctor2", "Dr. Meera Iyer", "doctor", None, "D-17"),
    ("doctor3", "Dr. Farah Khan", "doctor", None, "D-21"),
    ("nurse1", "Priya (nurse)", "nurse", None, None),
    ("labtech1", "Suresh (lab)", "lab_technician", None, None),
    ("pharma1", "Nikhil (pharmacy)", "pharmacist", None, None),
    ("billing1", "Rekha (billing)", "billing_officer", None, None),
    ("admin1", "Hospital Admin", "administrator", None, None),
    ("sre1", "On-call SRE", "sre", None, None),
]
DEMO_PASSWORD = "Passw0rd!"

TARIFF = {"REG": ("Registration fee", 100.0), "CONSULT": ("Consultation", None), "BED": ("Bed charge per day", None),
          "NURSING": ("Nursing charge per day", 800.0)}
TAX_RATE = 0.0  # healthcare services in this exercise are untaxed; kept as a parameter
