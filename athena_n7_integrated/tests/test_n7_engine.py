"""N7 Decimal engine (pure, no app): N7.1 material re-derivation, N7.2 cost engineering, N7.3 simulated
working capital, N7.4 illustrative stress and the N7.5 state transitions."""
from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal as D

import pytest

from app.n7 import engine
from app.n7.models import FinanceCaseRequest, N7Finding

POLICY, TARGET = D("15"), D("0.25")


def _line(n, mpn, q, price, charge="12"):
    ext = D(q) * D(price) + D(charge)
    return {"line": n, "mpn": mpn, "quoted_mpn": mpn, "q_required": q, "moq": 1, "pack_multiple": 1, "q_order": q,
            "price_breaks": [{"min_qty": 1, "unit_price": price}], "line_charges": [{"amount": charge}],
            "fx_rate": None, "extended_cost_base": str(ext), "supplier_id": f"SUP-{n}", "quote_sha256": "c" * 64}


SOURCING = {"build_quantity": 10, "base_currency": "INR", "indicative_total": "244.00", "_synthetic": False,
            "lines": [_line(1, "GRM32ER72A475KA88", 20, "6.50"), _line(2, "SRP1270-220M", 10, "9.00")]}
BOM = [{"line": 1, "dnp": False}, {"line": 2, "dnp": False}, {"line": 3, "dnp": True}]
TERMS = {"unit_price": "500", "quantity": 10,
         "receipts": [{"movement_id": "R-ADV", "date": "2027-01-10", "amount": "1500", "milestone": "ADVANCE"},
                      {"movement_id": "R-DEL", "date": "2027-03-15", "amount": "3500", "milestone": "ON_DELIVERY"}]}


def _cost(cid, cat, amount):
    return {"cost_id": cid, "category": cat, "amount": amount, "currency": "INR", "source_node": "INTERNAL",
            "description": "test cost", "evidence": [{"kind": "INTERNAL_ESTIMATE", "ref": "est-1"}]}


def _mfg(cid, cat, basis, unit, qty, total=None):
    return {"cost_id": cid, "category": cat, "basis": basis, "unit_amount": unit, "quantity": qty,
            "total": total or str(D(unit) * qty), "currency": "INR", "description": "test mfg",
            "evidence": [{"kind": "INTERNAL_ESTIMATE", "ref": "est-1"}]}


def _pay(mid, ref, amount, d):
    return {"movement_id": mid, "direction": "OUT", "date": d, "amount": amount, "currency": "INR", "cost_ref": ref}


BASE_CASE = {
    "case_ref": "C-1", "prd_id": "PSU-120W", "sourcing_handoff": {"artifact_id": "PRC-X-N7", "revision": "A"},
    "n6_terms": {"terms_id": "T", "version": 1}, "release_source_id": "SRC-FIN",
    "development_costs": [_cost("NRE-DESIGN", "NRE_DESIGN", "1000"), _cost("VAL-TEST", "VALIDATION_TESTING", "500")],
    "manufacturing_costs": [_mfg("EMS", "EMS_ASSEMBLY", "PER_UNIT", "80", 10), _mfg("TEST", "TESTING", "PER_UNIT", "20", 10),
                            _mfg("FREIGHT", "FREIGHT", "LOT", "150", 1)],
    "allowances": [_cost("WARRANTY", "WARRANTY_ALLOWANCE", "100"), _cost("FINANCING", "FINANCING_ALLOWANCE", "60")],
    "additional_costs": [_cost("PM", "PROGRAM_MANAGEMENT", "100")],
    "contingency_rate": "0.05", "target_margin": "0.25",
    "supplier_payments": [_pay("P-MAT", "MATERIAL", "244.00", "2027-01-15"), _pay("P-NRE", "NRE-DESIGN", "1000", "2027-01-20"),
                          _pay("P-PM", "PM", "100", "2027-02-01"), _pay("P-VAL", "VAL-TEST", "500", "2027-02-10"),
                          _pay("P-EMS", "EMS", "800", "2027-02-25"), _pay("P-TEST", "TEST", "200", "2027-02-25"),
                          _pay("P-FRT", "FREIGHT", "150", "2027-03-05"), _pay("P-WAR", "WARRANTY", "100", "2027-03-20"),
                          _pay("P-FIN", "FINANCING", "60", "2027-03-31")],
    "funding": {"opening_cash": "2500", "minimum_cash_buffer": "500", "as_of": "2027-01-01", "currency": "INR"},
    "stress": {"material_escalation_pct": "10", "non_material_escalation_pct": "5", "customer_delay_days": 30,
               "added_costs": [{"cost_id": "S-EXP", "amount": "120", "date": "2027-03-01", "description": "expedite"}]},
}


def run(case=None, sourcing=None, terms=None, bom=None, unresolved=None, **over):
    c = copy.deepcopy(case or BASE_CASE)
    c.update(over)
    return engine.analyze(FinanceCaseRequest.model_validate(c), copy.deepcopy(sourcing or SOURCING),
                          bom if bom is not None else BOM, copy.deepcopy(terms or TERMS), unresolved or {}, POLICY, TARGET)


def codes(res, outcome=None):
    return {f.code for f in res["findings"] if outcome is None or f.outcome == outcome}


def test_reference_case_math():
    r = run()
    c = r["cost"]
    assert r["state"] == "INTERNAL_FINANCE_DRAFT_READY", [(f.code, f.message) for f in r["findings"]]
    assert c["material_baseline"] == D("244.00") and c["development_total"] == D("1500")
    assert c["manufacturing_total"] == D("1150") and c["baseline_cost"] == D("2894.00")
    assert c["additional_costs"] == D("260") and c["contingency"] == D("157.70")
    assert c["revised_cost"] == D("3311.70") and c["revenue"] == D("5000")
    assert c["contribution_margin_pct"] == D("33.7660") and c["contribution"] == D("1688.30")
    assert (c["p_min_project"], c["p_min_unit"]) == (D("4415.60"), D("441.56"))
    assert c["development_per_unit"] == D("150.0000") and c["revised_unit_cost"] == D("331.1700")


def test_daily_cash_movements_and_minimum_balance():
    cash = run()["cash"]
    assert [(str(x["date"]), x["balance"]) for x in cash["daily"]][:3] == [
        ("2027-01-10", D("4000")), ("2027-01-15", D("3756.00")), ("2027-01-20", D("2756.00"))]
    same_day = next(x for x in cash["daily"] if x["date"] == date(2027, 2, 25))
    assert (same_day["outflow"], same_day["net"]) == (D("1000"), D("-1000"))          # EMS + TEST netted
    assert (cash["min_balance"], cash["min_balance_date"]) == (D("1006.00"), date(2027, 3, 5))
    assert cash["funding_gap"] == 0 and cash["end_balance"] == D("4346.00")
    assert cash["bank_verified"] is False and cash["funding_basis"] == "SIMULATED"
    assert cash["receipts_total"] == D("5000") and cash["payments_total"] == cash["planned_cost"] == D("3154.00")
    assert all(x["difference"] == 0 for x in cash["reconciliation"])


def test_stress_scenario_is_illustrative_and_checked_against_buffer():
    s = run()["stress"]
    assert s["illustrative"] is True and s["breach"] is False
    assert (s["min_balance"], s["min_balance_date"]) == (D("556.10"), date(2027, 3, 31))
    # material ×1.10, non-material ×1.05, contingency on the stressed base: 3050.9 + 393 + 172.20
    assert s["revised_cost"] == D("3616.10") and s["contribution_margin_pct"] == D("27.6780")
    assert s["margin_delta_pct"] == D("-6.0880")


def test_opening_balance_is_the_minimum_when_receipts_come_first():
    case = copy.deepcopy(BASE_CASE)
    case["funding"]["opening_cash"] = "600"
    case["funding"]["minimum_cash_buffer"] = "600"
    r = run(case)
    assert "CASH_BUFFER_BREACH" in codes(r, "BLOCK") and r["state"] == "BLOCK"
    assert r["cash"]["funding_gap"] == D("600") - r["cash"]["min_balance"]


@pytest.mark.parametrize("mutate, code, state", [
    (lambda c, s, t: t.update(unit_price="360"), "MARGIN_BELOW_POLICY", "BLOCK"),
    (lambda c, s, t: t["receipts"].append({"movement_id": "R-X", "date": "2027-04-01", "amount": "1",
                                           "milestone": "EXTRA"}), "RECEIPTS_EXCEED_REVENUE", "BLOCK"),
    (lambda c, s, t: c["funding"].update(opening_cash="100"), "CASH_BUFFER_BREACH", "BLOCK"),
    (lambda c, s, t: s["lines"][0].update(extended_cost_base="100.00"), "MATERIAL_BASELINE_INVALID", "BLOCK"),
    (lambda c, s, t: s.update(indicative_total="250.00"), "MATERIAL_BASELINE_INVALID", "BLOCK"),
    (lambda c, s, t: s["lines"][1].update(quoted_mpn="SRP1270-220M-TR"), "MATERIAL_BASELINE_INVALID", "BLOCK"),
    (lambda c, s, t: s["lines"][1].update(quote_sha256=None), "MATERIAL_BASELINE_INVALID", "BLOCK"),
    (lambda c, s, t: c["supplier_payments"].pop(), "COSTS_NOT_IN_CASH_SCHEDULE", "REWORK"),
    (lambda c, s, t: c["supplier_payments"][0].update(amount="200.00"), "COSTS_NOT_IN_CASH_SCHEDULE", "REWORK"),
    (lambda c, s, t: c["supplier_payments"][1].update(amount="1100"), "CASH_SCHEDULE_EXCEEDS_COST", "REWORK"),
    (lambda c, s, t: c["supplier_payments"][1].update(date="2026-12-31"), "MOVEMENT_BEFORE_OPENING", "REWORK"),
    (lambda c, s, t: c["stress"]["added_costs"][0].update(amount="200"), "STRESS_BUFFER_BREACH", "REWORK"),
    (lambda c, s, t: t.update(quantity=12), "QUANTITY_MISMATCH", "REWORK"),
    (lambda c, s, t: c["manufacturing_costs"][0].update(total="700"), "MANUFACTURING_TOTAL_MISMATCH", "REWORK"),
    (lambda c, s, t: c["manufacturing_costs"][0].update(quantity=5, total="400"), "MANUFACTURING_TOTAL_MISMATCH",
     "REWORK"),
])
def test_guardrails(mutate, code, state):
    c, s, t = copy.deepcopy(BASE_CASE), copy.deepcopy(SOURCING), copy.deepcopy(TERMS)
    mutate(c, s, t)
    r = run(c, s, t)
    assert code in codes(r) and r["state"] == state, [(f.code, f.message) for f in r["findings"]]


def test_uncovered_bom_line_blocks_but_dnp_does_not():
    assert run(bom=BOM + [{"line": 4, "dnp": False}])["state"] == "BLOCK"
    assert run(bom=BOM)["state"] == "INTERNAL_FINANCE_DRAFT_READY"


def test_unresolved_evidence_requires_rework():
    r = run(unresolved={"NRE-DESIGN": "NOPE-1@A does not resolve to an N0 PASS artifact"})
    assert r["state"] == "REWORK" and "EVIDENCE_UNRESOLVED" in codes(r, "REWORK")


def test_info_flags_do_not_change_the_state():
    case = copy.deepcopy(BASE_CASE)
    case["allowances"] = []
    case["supplier_payments"] = [p for p in case["supplier_payments"] if p["cost_ref"] not in ("WARRANTY", "FINANCING")]
    terms = copy.deepcopy(TERMS)
    terms["receipts"] = terms["receipts"][:1] + [{"movement_id": "R-DEL", "date": "2027-03-15", "amount": "3000",
                                                   "milestone": "ON_DELIVERY"}]
    r = run(case, terms=terms, synthetic=True)
    assert {"NO_WARRANTY_ALLOWANCE", "NO_FINANCING_ALLOWANCE", "RECEIPTS_PARTIALLY_SCHEDULED", "SYNTHETIC_DRAFT",
            "SIMULATED_FUNDING"} <= codes(r, "INFO")
    assert r["state"] == "INTERNAL_FINANCE_DRAFT_READY"


def test_stressed_margin_below_policy_is_informational():
    c = copy.deepcopy(BASE_CASE)
    c["stress"]["material_escalation_pct"] = "400"
    c["stress"]["added_costs"] = []
    c["funding"]["opening_cash"] = "5000"
    r = run(c)
    assert "STRESS_MARGIN_BELOW_POLICY" in codes(r, "INFO") and r["stress"]["contribution_margin_pct"] < POLICY
    assert r["state"] == "INTERNAL_FINANCE_DRAFT_READY"                 # illustrative: the base case decides


@pytest.mark.parametrize("outcomes, state", [
    ([], "INTERNAL_FINANCE_DRAFT_READY"), (["INFO"], "INTERNAL_FINANCE_DRAFT_READY"), (["INFO", "REWORK"], "REWORK"),
    (["REWORK", "BLOCK"], "BLOCK"), (["BLOCK"], "BLOCK")])
def test_state_precedence(outcomes, state):
    fs = [N7Finding(code="X", outcome=o, stage="N7.5", message="m") for o in outcomes]
    assert engine.decide(fs) == state


def test_engine_is_deterministic():
    a, b = run(), run()
    assert a["cost"] == b["cost"] and a["cash"] == b["cash"] and a["stress"] == b["stress"]
    assert [f.model_dump() for f in a["findings"]] == [f.model_dump() for f in b["findings"]]


def test_default_target_margin_applies_when_the_case_gives_none():
    r = run(target_margin=None)
    assert r["cost"]["target_margin"] == TARGET and r["cost"]["p_min_unit"] == D("441.56")


def test_every_finding_code_is_catalogued():
    assert set(engine.RULES) >= {"MATERIAL_BASELINE_INVALID", "MARGIN_BELOW_POLICY", "RECEIPTS_EXCEED_REVENUE",
                                 "COSTS_NOT_IN_CASH_SCHEDULE", "CASH_BUFFER_BREACH", "STRESS_BUFFER_BREACH"}
    assert {v[0] for v in engine.RULES.values()} == {"BLOCK", "REWORK", "INFO"}
