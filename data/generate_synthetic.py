"""Synthetic data plan (Phase 1). Exports the fixed-seed synthetic dataset to CSV for review.

    python data/generate_synthetic.py            -> data/out/*.csv

Services seed the same data automatically on first start (SEED_SYNTHETIC_DATA=true), so IDs line up across
databases without any cross-service joins. Everything is fictional; no real patient data is ever used.
"""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
from common import synthetic as s  # noqa: E402

out = Path(__file__).parent / "out"
out.mkdir(exist_ok=True)


def write(name, header, rows):
    with open(out / f"{name}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    print(f"{name:12s} {len(rows):4d} rows")


write("patients", ["id", "first_name", "last_name", "dob", "gender", "phone", "email", "address", "insurance_id"],
      [[p[k] for k in ("id", "first_name", "last_name", "dob", "gender", "phone", "email", "address", "insurance_id")] for p in s.patients()])
write("departments", ["id", "name", "block"], s.DEPARTMENTS)
write("doctors", ["id", "name", "department_id", "specialty", "consult_fee"], s.DOCTORS)
write("drugs", ["id", "name", "category", "unit_price", "stock", "reorder_level", "max_daily_dose_mg", "allergy_class"], s.DRUGS)
write("lab_tests", ["code", "name", "unit", "low", "high", "critical_low", "critical_high", "price", "group"], s.LAB_TESTS)
write("wards", ["id", "name", "type", "beds", "daily_rate"], s.WARDS)
write("users", ["username", "display_name", "role", "patient_id", "doctor_id"], s.USERS)
write("allergies", ["patient_id", "substance", "reaction", "severity"], [[pid, *a] for pid, items in s.ALLERGIES.items() for a in items])
print(f"seed {s.SEED}; demo password for all users: {s.DEMO_PASSWORD}")
