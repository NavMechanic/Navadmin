"""N0 release policy for N7 finance dossiers (FINANCE_DOSSIER → N6 only): the shared Decimal finance
helpers, recomputation of every figure, simulated-funding / bank-verification labelling, and the
prohibition on binding commitments or routing beyond N6 commercial review."""
from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest

from app.models import NONBINDING_FINANCE_LABEL, SIMULATED_FUNDING_LABEL
from app.rules import (canonical_json, contingency_amount, contribution_margin_pct, daily_cash, minimum_balance,
                       minimum_selling_price, revised_cost, sha256_hex, stress_movements)
from conftest import codes
from test_design_artifacts import _art
from test_sourcing_artifacts import _handoff, _hart, src  # noqa: F401  (fixture re-export)

AS_OF = date(2027, 1, 1)


# ----------------------------------------------------------------------------------------------
# shared helpers
# ----------------------------------------------------------------------------------------------
def test_revised_cost_margin_and_price_floor():
    base, add = D("1744.00"), D("100")
    cont = contingency_amount(base + add, D("0.05"))
    assert cont == D("92.20") and revised_cost(base, add, cont) == D("1936.20")
    assert contribution_margin_pct(D("3000"), D("1936.20")) == D("35.4600")
    assert minimum_selling_price(D("1936.20"), D("0.25")) == D("2581.60")
    assert minimum_selling_price(D("1936.20"), D("0.25"), 10) == D("258.16")
    assert minimum_selling_price(D("1000"), D("0.3"), 3) == D("476.20")            # 476.190… rounds UP
    assert contribution_margin_pct(D("476.20") * 3, D("1000")) >= D("30")


@pytest.mark.parametrize("bad", [(D("1"), D("1")), (D("1"), D("-0.1"))])
def test_price_floor_rejects_impossible_margins(bad):
    with pytest.raises(ValueError):
        minimum_selling_price(*bad)


def test_daily_cash_nets_same_day_and_counts_the_opening_balance():
    mv = [{"date": "2027-01-05", "direction": "OUT", "amount": "600"},
          {"date": "2027-01-05", "direction": "IN", "amount": "100"},
          {"date": "2027-02-01", "direction": "IN", "amount": "1000"}]
    rows = daily_cash(D("500"), mv)
    assert [(r["date"].isoformat(), r["net"], r["balance"]) for r in rows] == [
        ("2027-01-05", D("-500"), D("0")), ("2027-02-01", D("1000"), D("1000"))]
    assert minimum_balance(D("500"), mv, AS_OF) == (D("0"), date(2027, 1, 5))
    assert minimum_balance(D("500"), [{"date": "2027-03-01", "direction": "IN", "amount": "5"}], AS_OF) == \
        (D("500"), AS_OF)


def test_stress_escalates_payments_delays_receipts_and_adds_costs_once():
    mv = [{"date": "2027-01-05", "direction": "OUT", "amount": "100", "cost_class": "MATERIAL"},
          {"date": "2027-01-06", "direction": "OUT", "amount": "100", "cost_class": "NON_MATERIAL"},
          {"date": "2027-01-10", "direction": "IN", "amount": "300"}]
    s = stress_movements(mv, D("10"), D("5"), 30, [{"date": "2027-01-07", "amount": "20"}])
    assert [(x["date"].isoformat(), x["direction"], x["amount"]) for x in s] == [
        ("2027-01-05", "OUT", D("110.0")), ("2027-01-06", "OUT", D("105.00")), ("2027-02-09", "IN", D("300")),
        ("2027-01-07", "OUT", D("20"))]


# ----------------------------------------------------------------------------------------------
# dossier builder: every figure derived with the shared helpers, so tests vary inputs only
# ----------------------------------------------------------------------------------------------
def _moves(opening_extra: dict | None = None, drop: str | None = None, extra=()):
    mv = [("M-1", "OUT", "2027-01-05", "244.00", "MATERIAL", "MATERIAL"),
          ("M-2", "OUT", "2027-01-10", "1000", "DEV-1", "NON_MATERIAL"),
          ("M-3", "OUT", "2027-02-01", "500", "MFG-1", "NON_MATERIAL"),
          ("M-4", "OUT", "2027-02-15", "100", "ALW-1", "NON_MATERIAL"),
          ("R-1", "IN", "2027-02-20", "1500", None, None), ("R-2", "IN", "2027-03-20", "1500", None, None)]
    out = [{"movement_id": i, "direction": d, "date": dt, "amount": a, "cost_ref": ref, "cost_class": cc}
           for i, d, dt, a, ref, cc in mv if i != drop]
    return out + list(extra)


def _dossier(unit_price="300", opening="3000", buffer="500", moves=None, stress=None, **over) -> dict:
    material, dev, mfg, add, rate, target, qty = D("244.00"), D("1000"), D("500"), D("100"), D("0.05"), D("0.25"), 10
    base = material + dev + mfg
    cont = contingency_amount(base + add, rate)
    rc = revised_cost(base, add, cont)
    revenue = D(unit_price) * qty
    moves = moves if moves is not None else _moves()
    low, low_date = minimum_balance(D(opening), moves, AS_OF)
    stress = stress or {"material_escalation_pct": "10", "non_material_escalation_pct": "5", "customer_delay_days": 30,
                        "added_costs": [{"movement_id": "S-1", "direction": "OUT", "date": "2027-02-10",
                                         "amount": "50", "cost_class": "NON_MATERIAL"}]}
    smoves = stress_movements(moves, D(stress["material_escalation_pct"]), D(stress["non_material_escalation_pct"]),
                              stress["customer_delay_days"], stress["added_costs"])
    slow, slow_date = minimum_balance(D(opening), smoves, AS_OF)
    p = {"dossier_id": "N7D-1", "target": "N6", "project_id": "PRJ-D", "prd_ref": "PRD-1@A", "sourcing_ref": "PRC-1@A",
         "bom_ref": "BOM-1@B", "n6_terms_ref": "N6T-1@1", "case_id": "N7C-1", "assessment_id": "N7A-1",
         "assessment_sha256": "e" * 64, "review_id": "N7V-1", "approved_by": "fa", "prepared_by": ["fan"],
         "state": "INTERNAL_FINANCE_DRAFT_READY", "currency": "INR", "quantity": qty, "unit_price": unit_price,
         "material_baseline": str(material), "development_total": str(dev), "manufacturing_total": str(mfg),
         "baseline_cost": str(base), "additional_costs": str(add), "contingency_rate": str(rate),
         "contingency": str(cont), "revised_cost": str(rc), "revenue": str(revenue),
         "contribution_margin_pct": str(contribution_margin_pct(revenue, rc)), "target_margin": str(target),
         "min_margin_policy_pct": "15", "p_min_project": str(minimum_selling_price(rc, target)),
         "p_min_unit": str(minimum_selling_price(rc, target, qty)),
         "cash": {"opening_cash": opening, "minimum_cash_buffer": buffer, "as_of": AS_OF.isoformat(),
                  "funding_basis": "SIMULATED", "bank_verified": False, "funding_label": SIMULATED_FUNDING_LABEL,
                  "min_balance": str(low), "min_balance_date": low_date.isoformat(), "movements": moves},
         "stress": {"assumptions": stress, "min_balance": str(slow), "min_balance_date": slow_date.isoformat(),
                    "revised_cost": str(rc), "contribution_margin_pct": "0", "illustrative": True},
         "binding": False, "nonbinding_scope": NONBINDING_FINANCE_LABEL}
    for k, v in over.items():
        if k.startswith("cash__"):
            p["cash"][k[6:]] = v
        else:
            p[k] = v
    return p


@pytest.fixture
def fin(src):  # noqa: F811
    src.source("SRC-FIN", permitted_use=("COMMERCIAL", "FINANCE"))
    assert src.evaluate(_hart(_handoff()))["decision"]["decision"] == "PASS"            # PRC-1@A, target N7
    return src


def _dart(payload: dict, purpose: str = "COMMERCIAL", **over) -> dict:
    a = {**_art("FIN-1", "FINANCE_DOSSIER", payload, purpose), "source_id": "SRC-FIN",
         "source_artifact_ids": ["PRC-1@A", "BOM-1@B"]}
    a.update(over)
    a["source_sha256"] = sha256_hex(canonical_json(a["payload"]))
    return a


def test_finance_dossier_passes_and_routes_only_to_n6(fin):
    res = fin.evaluate(_dart(_dossier()))
    assert res["decision"]["decision"] == "PASS", res["decision"]["explanation"]
    assert res["decision"]["allowed_destinations"] == ["N6"]
    fin_only = fin.evaluate(_dart(_dossier(), purpose="FINANCE", artifact_id="FIN-2"))
    assert fin_only["decision"]["allowed_destinations"] == []          # never to N7 / N5 procurement / bid release


@pytest.mark.parametrize("over, code", [
    ({"cash__bank_verified": True}, "BANK_VERIFICATION_CLAIMED"),
    ({"binding": True}, "BINDING_COMMITMENT_PROHIBITED"),
    ({"nonbinding_scope": "Final price approved"}, "NONBINDING_SCOPE_MISSING"),
    ({"cash__funding_label": "funds in bank"}, "NONBINDING_SCOPE_MISSING"),
    ({"state": "REWORK"}, "FINANCE_STATE_NOT_READY"),
    ({"approved_by": "fan"}, "SEPARATION_OF_DUTIES"),
    ({"revised_cost": "1900.00"}, "FINANCE_RECOMPUTE_MISMATCH"),
    ({"contribution_margin_pct": "40"}, "FINANCE_RECOMPUTE_MISMATCH"),
    ({"p_min_unit": "250.00"}, "FINANCE_RECOMPUTE_MISMATCH"),
    ({"contingency": "0"}, "FINANCE_RECOMPUTE_MISMATCH"),
    ({"cash__min_balance": "2000"}, "FINANCE_RECOMPUTE_MISMATCH"),
    ({"sourcing_ref": "PRC-OTHER@A"}, "FINANCE_INPUT_UNLOCKED"),
    ({"material_baseline": "200.00", "baseline_cost": "1700.00"}, "FINANCE_INPUT_UNLOCKED"),
])
def test_finance_hard_policies_block(fin, over, code):
    res = fin.evaluate(_dart(_dossier(**over)))
    assert res["decision"]["decision"] == "BLOCK" and code in codes(res), res["decision"]["explanation"]


def test_margin_below_policy_blocks(fin):
    res = fin.evaluate(_dart(_dossier(unit_price="215")))                    # (2150 - 1936.20) / 2150 = 9.94 %
    assert res["decision"]["decision"] == "BLOCK" and "MARGIN_BELOW_POLICY" in codes(res)


def test_cash_buffer_breach_blocks(fin):
    res = fin.evaluate(_dart(_dossier(opening="1800")))                     # dips to -44 on 15 Feb
    assert "CASH_BUFFER_BREACH" in codes(res) and res["decision"]["decision"] == "BLOCK"


def test_receipts_beyond_revenue_block(fin):
    extra = [{"movement_id": "R-3", "direction": "IN", "date": "2027-04-01", "amount": "100"}]
    assert "RECEIPTS_EXCEED_REVENUE" in codes(fin.evaluate(_dart(_dossier(moves=_moves(extra=extra)))))


def test_payment_schedule_must_cover_planned_cost(fin):
    assert "CASH_SCHEDULE_INCOMPLETE" in codes(fin.evaluate(_dart(_dossier(moves=_moves(drop="M-3")))))


def test_stress_breach_blocks_release(fin):
    stress = {"material_escalation_pct": "300", "non_material_escalation_pct": "200", "customer_delay_days": 120,
              "added_costs": []}
    assert "STRESS_BUFFER_BREACH" in codes(fin.evaluate(_dart(_dossier(stress=stress))))


def test_synthetic_drafts_are_accepted_only_as_labelled_concept_drafts(fin):
    ok = fin.evaluate(_dart(_dossier(synthetic_draft=True), synthetic=True, release_stage="CONCEPT"))
    assert ok["decision"]["decision"] == "PASS", ok["decision"]["explanation"]
    late = fin.evaluate(_dart(_dossier(synthetic_draft=True), synthetic=True, release_stage="PROTOTYPE",
                              artifact_id="FIN-3"))
    assert late["decision"]["decision"] == "BLOCK"
