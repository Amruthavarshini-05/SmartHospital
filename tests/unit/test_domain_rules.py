"""Unit tests for business rules (section 10.1): reference-range flagging, invoice totals, claim rules."""
from types import SimpleNamespace

from conftest import load_service

lab = load_service("lab", "services/lab/app/main.py")
billing = load_service("billing", "services/billing/app/main.py")

K = SimpleNamespace(low=3.5, high=5.1, critical_low=2.5, critical_high=6.5)


def test_flag_normal_low_high():
    assert lab.flag_value(K, 4.2) == "normal"
    assert lab.flag_value(K, 3.0) == "low"
    assert lab.flag_value(K, 5.5) == "high"


def test_flag_critical_thresholds_are_inclusive():
    assert lab.flag_value(K, 6.5) == "critical_high"
    assert lab.flag_value(K, 7.1) == "critical_high"
    assert lab.flag_value(K, 2.5) == "critical_low"


def test_invoice_totals_reconcile():
    items = [{"qty": 1, "unit_price": 500.0}, {"qty": 3, "unit_price": 2.0}, {"qty": 2, "unit_price": 2500.0}]
    subtotal, tax, total = billing.compute_totals(items)
    assert subtotal == 5506.0 and total == subtotal + tax


def _inv(type_="ipd", items=None, total=10000.0):
    return SimpleNamespace(type=type_, total=total, items=items or [
        {"code": "BED-W-PVT", "description": "Private room", "qty": 2, "unit_price": 6000.0},
        {"code": "CONSULT", "description": "Consultation", "qty": 1, "unit_price": 500.0}])


def test_claim_precheck_lists_missing_documents():
    findings = billing.precheck_rules(_inv(), "INS-1", ["itemised_bill"])
    missing = [f for f in findings if f["code"] == "MISSING_DOCUMENT"]
    assert len(missing) == 5 and all(f["severity"] == "blocker" for f in missing)


def test_claim_precheck_room_rent_cap_and_policy():
    findings = billing.precheck_rules(_inv(), None, billing.REQUIRED_DOCS["ipd"])
    codes = {f["code"] for f in findings}
    assert "ROOM_RENT_CAP" in codes and "NO_POLICY" in codes


def test_claim_precheck_clean():
    inv = _inv("opd", [{"code": "CONSULT", "description": "c", "qty": 1, "unit_price": 500.0}], 500.0)
    assert billing.precheck_rules(inv, "INS-9", billing.REQUIRED_DOCS["opd"]) == []
