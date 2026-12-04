"""N7.5 deterministic guardrails through the API: rejected requests (bank-verification claims, duplicates,
malformed cost schedules, superseded inputs) and BLOCK / REWORK states (receipts > revenue, unscheduled
costs, cash buffer, margin policy, stress, unresolved evidence)."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from n7_support import PID, RECEIPTS, codes


def _detail(r):
    return r.json()["detail"]["code"]


@pytest.mark.parametrize("funding", [{"basis": "BANK_CONFIRMED"}, {"bank_verified": True},
                                     {"basis": "BANK_CONFIRMED", "bank_verified": True}])
def test_false_bank_verification_claim_is_rejected(ready7, funding):
    body = ready7.case(f"BANK-{len(funding)}-{sorted(funding)[0]}")
    body["funding"].update(funding)
    r = ready7.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body)
    assert r.status_code == 422 and _detail(r) == "BANK_VERIFICATION_CLAIMED"


def test_bank_claim_is_rejected_before_any_input_is_resolved(ready7):
    body = ready7.case("BANK-FIRST", n6_terms={"terms_id": "NO-SUCH-TERMS", "version": 1})
    body["funding"]["bank_verified"] = True
    r = ready7.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body)
    assert r.status_code == 422 and _detail(r) == "BANK_VERIFICATION_CLAIMED"


def test_duplicate_case_is_rejected(ready7):
    f = ready7
    f.analyze(f.case("DUP-1"))
    r = f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=f.case("DUP-1", contingency_rate="0.06"))
    assert r.status_code == 409 and _detail(r) == "DUPLICATE_CASE"
    r = f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan2", json=f.case("DUP-1"))
    assert r.status_code == 409 and _detail(r) == "DUPLICATE_CASE"


@pytest.mark.parametrize("mutate, code", [
    (lambda b: b["supplier_payments"].append({**b["supplier_payments"][0], "movement_id": "P-X",
                                              "cost_ref": "NOPE"}), "UNKNOWN_COST_REF"),
    (lambda b: b["supplier_payments"][0].update(direction="IN"), "PAYMENT_DIRECTION"),
    (lambda b: b["supplier_payments"].append({**b["supplier_payments"][0], "movement_id": "P-S",
                                              "cost_ref": "S-EXPEDITE"}), "UNKNOWN_COST_REF"),
    (lambda b: b["supplier_payments"].append(dict(b["supplier_payments"][0])), "DUPLICATE_MOVEMENT_ID"),
    (lambda b: b["allowances"][0].update(category="NRE_DESIGN"), "CATEGORY_MISMATCH"),
    (lambda b: b["development_costs"][0].update(category="WARRANTY_ALLOWANCE"), "CATEGORY_MISMATCH"),
    (lambda b: b["additional_costs"][0].update(cost_id="EMS"), "DUPLICATE_COST_ID"),
    (lambda b: b["additional_costs"][0].update(cost_id="MATERIAL"), "DUPLICATE_COST_ID"),
    (lambda b: b["additional_costs"][0].update(currency="USD"), "CURRENCY_MISMATCH"),
    (lambda b: b["funding"].update(currency="USD"), "CURRENCY_MISMATCH"),
])
def test_malformed_cases_are_rejected(ready7, mutate, code):
    body = ready7.case(f"BAD-{code}-{id(mutate)}")
    mutate(body)
    r = ready7.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body)
    assert r.status_code == 422 and _detail(r) == code, r.text


def test_receipts_exceeding_revenue_block(ready7):
    f = ready7
    f.terms(terms_id="N6T-HIGH", receipts=RECEIPTS + [{"movement_id": "R-X", "date": "2027-04-01", "amount": "10",
                                                        "milestone": "EXTRA"}])
    a = f.analyze(f.case("G-RECEIPTS", n6_terms={"terms_id": "N6T-HIGH", "version": 1}))
    assert a["state"] == "BLOCK" and "RECEIPTS_EXCEED_REVENUE" in codes(a, "BLOCK")


def test_margin_below_policy_blocks(ready7):
    f = ready7
    f.terms(terms_id="N6T-LOW", unit_price="360",
            receipts=[{"movement_id": "R-1", "date": "2027-01-10", "amount": "3600", "milestone": "ADVANCE"}])
    a = f.analyze(f.case("G-MARGIN", n6_terms={"terms_id": "N6T-LOW", "version": 1}))
    assert a["state"] == "BLOCK" and "MARGIN_BELOW_POLICY" in codes(a, "BLOCK")
    assert a["cost"]["contribution_margin_pct"] == "8.0083"


def test_costs_not_fully_in_cash_schedule_need_rework(ready7):
    f = ready7
    body = f.case("G-SCHED")
    body["supplier_payments"] = [p for p in body["supplier_payments"] if p["cost_ref"] != "WARRANTY"]
    a = f.analyze(body)
    assert a["state"] == "REWORK" and "COSTS_NOT_IN_CASH_SCHEDULE" in codes(a, "REWORK")
    rec = next(x for x in a["cash"]["reconciliation"] if x["cost_ref"] == "WARRANTY")
    assert (rec["planned"], rec["scheduled"]) == ("100", "0")


def test_cash_below_buffer_blocks(ready7):
    f = ready7
    body = f.case("G-BUFFER")
    body["funding"]["opening_cash"] = "1000"
    a = f.analyze(body)
    assert a["state"] == "BLOCK" and "CASH_BUFFER_BREACH" in codes(a, "BLOCK")
    assert a["cash"]["min_balance"] == "-494.00" and a["cash"]["funding_gap"] == "994.00"


def test_stress_breaching_the_buffer_needs_rework(ready7):
    f = ready7
    body = f.case("G-STRESS")
    body["stress"]["added_costs"][0]["amount"] = "200"
    a = f.analyze(body)
    assert a["state"] == "REWORK" and "STRESS_BUFFER_BREACH" in codes(a, "REWORK")
    assert a["stress"]["breach"] is True and D(a["stress"]["min_balance"]) == D("476.10")   # exact, unrounded


def test_unresolved_n0_evidence_needs_rework(ready7):
    f = ready7
    body = f.case("G-EVIDENCE")
    body["development_costs"][1]["evidence"] = [{"kind": "N0_ARTIFACT", "ref": "NOPE-1@A"}]
    body["allowances"][0]["evidence"] = [{"kind": "N0_ARTIFACT", "ref": f._bom_ref, "sha256": "d" * 64}]
    a = f.analyze(body)
    assert a["state"] == "REWORK"
    msgs = [x["message"] for x in a["findings"] if x["code"] == "EVIDENCE_UNRESOLVED"]
    assert any("VAL-TEST" in m for m in msgs) and any("WARRANTY" in m and "hash" in m for m in msgs)


def test_superseded_terms_version_is_rejected(ready7):
    f = ready7
    f.terms(terms_id="N6T-REV")
    f.terms(terms_id="N6T-REV", unit_price="510")
    r = f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan",
                 json=f.case("G-TERMS", n6_terms={"terms_id": "N6T-REV", "version": 1}))
    assert r.status_code == 409 and _detail(r) == "TERMS_SUPERSEDED"
    assert f.terms(terms_id="N6T-REV", unit_price="510", expect=409)["detail"]["code"] == "DUPLICATE_TERMS"


def test_handoff_must_be_released_to_n7(ready7):
    f = ready7
    n6 = next(x for x in f.handoff["packages"] if x["target"] == "N6")
    body = f.case("G-N6ART", sourcing_handoff={"artifact_id": n6["artifact_id"], "revision": n6["revision"]})
    r = f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body)
    assert r.status_code == 409 and _detail(r) == "NOT_RELEASED_TO_NODE"


def test_project_and_prd_must_match(ready7):
    f = ready7
    r = f.c.post("/v1/n7/projects/PRJ-OTHER/analyze", "fan", json=f.case("G-PROJ"))
    assert r.status_code == 409 and _detail(r) == "PROJECT_MISMATCH"
    r = f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=f.case("G-PRD", prd_id="OTHER-PRD"))
    assert r.status_code == 409 and _detail(r) == "PRD_MISMATCH"
