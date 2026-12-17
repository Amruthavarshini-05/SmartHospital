"""Deterministic agent logic: pharmacy checks, triage vitals triggers, parsing, surge rules, grounding."""
from datetime import date

from operations.agent import surge_warnings
from pharmacy_safety.agent import check_prescription
from shared.textparse import numbers_grounded, parse_choice, parse_date, detect_department
from triage.agent import vitals_escalation

STOCK = {"DRG-005": {"allergy_class": None, "category": "anticoagulant", "max_daily_dose_mg": 10, "stock": 150},
         "DRG-006": {"allergy_class": "NSAIDs", "category": "nsaid", "max_daily_dose_mg": 4000, "stock": 900},
         "DRG-002": {"allergy_class": "NSAIDs", "category": "nsaid", "max_daily_dose_mg": 2400, "stock": 800},
         "DRG-003": {"allergy_class": "Penicillin", "category": "antibiotic", "max_daily_dose_mg": 3000, "stock": 2}}


def item(i, name, dose, freq=1, days=5, qty=None):
    return {"drug_id": i, "drug_name": name, "dose_mg": dose, "frequency_per_day": freq, "days": days, "quantity": qty or freq * days}


def test_interaction_with_source():
    w = check_prescription([item("DRG-005", "Warfarin 5mg", 5), item("DRG-006", "Aspirin 75mg", 75)], [], STOCK)
    inter = [x for x in w if x["type"] == "interaction"]
    assert inter and inter[0]["severity"] == "major" and "Warfarin and aspirin" in inter[0]["source"]


def test_allergy_contraindicated():
    w = check_prescription([item("DRG-003", "Amoxicillin 500mg", 500, 3)], [{"substance": "Penicillin"}], STOCK)
    assert any(x["type"] == "allergy" and x["severity"] == "contraindicated" for x in w)
    assert any(x["type"] == "stock" for x in w)


def test_dose_and_duplicate():
    w = check_prescription([item("DRG-002", "Ibuprofen 400mg", 800, 4), item("DRG-006", "Aspirin 75mg", 75)], [], STOCK)
    types = {x["type"] for x in w}
    assert {"dose", "duplicate", "interaction"} <= types


def test_vitals_triggers():
    assert vitals_escalation({"spo2": 89, "pulse": 80})
    assert not vitals_escalation({"spo2": 98, "pulse": 80, "temp_c": 37.0})


def test_parsers():
    today = date(2026, 12, 17)  # Thursday
    assert parse_date("tomorrow morning", today) == date(2026, 12, 18)
    assert parse_date("next monday", today).weekday() == 0
    assert parse_choice("the second one", 2) == 1 and parse_choice("2", 2) == 1 and parse_choice("10:30", 2) is None
    assert detect_department("I need a skin doctor") == "Dermatology"


def test_surge_rules():
    d = {"occupancy": {"overall_ratio": 0.9, "wards": {"W-ICU": {"ratio": 1.0}}}, "waiting": {"waiting_now": 20, "avg_wait_min": 10},
         "lab": {"pending_orders": 3, "critical_alerts_24h": {}}}
    w = surge_warnings(d)
    assert len(w) == 3


def test_numbers_grounding():
    assert numbers_grounded("Total INR 1,200.00 for 2 items", {"1200.0", "2"})
    assert not numbers_grounded("Total INR 1,500.00", {"1200.0"})
