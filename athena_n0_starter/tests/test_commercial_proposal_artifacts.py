"""N0 policy for the N6 v2 internal bid package (COMMERCIAL_PROPOSAL): routed to no node, nonbinding,
synthetic-only, every figure recomputed (revenue, margin, security exposure, cash headroom) and locked to
the pinned N7 FINANCE_DOSSIER."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from app.models import NONBINDING_PROPOSAL_LABEL, SYNTHETIC_TENDER_LABEL
from app.rules import canonical_json, contribution_margin_pct, scale_pct, security_exposure, sha256_hex
from conftest import codes
from test_design_artifacts import _art
from test_finance_artifacts import _dart, _dossier, fin  # noqa: F401  (fixture re-export)
from test_sourcing_artifacts import src  # noqa: F401  (fixture re-export)

SHA = "b" * 64


def test_commercial_helpers_are_exact():
    assert scale_pct(D("10000"), D("-10")) == D("9000.00") and scale_pct(D("4750"), D("15")) == D("5462.50")
    assert security_exposure(D("10000"), D("5"), D("200")) == D("700.00")
    assert security_exposure(D("3333"), D("2.5"), D("0")) == D("83.33")                  # 83.325 → HALF_UP


@pytest.fixture
def cpr(fin):  # noqa: F811
    assert fin.evaluate(_dart(_dossier()))["decision"]["decision"] == "PASS"            # FIN-1@A, revised 1936.20
    fin.source("SRC-TENDER", permitted_use=("COMMERCIAL",), data_origin="SYNTHETIC")
    return fin


def _proposal(**over) -> dict:
    revenue, cost = D("3000"), D("1936.20")
    p = {"proposal_id": "N6P-1", "project_id": "PRJ-D", "tender_id": "TND-1", "tender_revision": 1,
         "tender_revision_sha256": SHA, "assessment_id": "N6CA-1", "assessment_sha256": "c" * 64, "review_id": "N6R-1",
         "approved_by": "apr", "prepared_by": ["co"], "bid_recommendation": "BID_CANDIDATE_FOR_INTERNAL_REVIEW",
         "data_origin": "SYNTHETIC", "data_label": SYNTHETIC_TENDER_LABEL, "binding": False,
         "external_submission": "NOT_PERFORMED", "proposal_scope": NONBINDING_PROPOSAL_LABEL, "currency": "INR",
         "unit_price": "300", "quantity": 10, "revenue": str(revenue), "project_cost": str(cost),
         "cost_basis_ref": "FIN-1@A", "contribution_margin_pct": str(contribution_margin_pct(revenue, cost)),
         "min_margin_policy_pct": "15", "performance_security_pct": "5", "emd_amount": "100",
         "security_exposure": str(security_exposure(revenue, D("5"), D("100"))), "cash_min_balance": "1200",
         "cash_buffer": "500", "cash_headroom": "700", "mandatory_clauses": 2, "mandatory_verified": 2,
         "required_documents": 3, "documents_prepared": 3,
         "entries": [{"name": "tender_revision", "sha256": SHA}, {"name": "assessment", "sha256": "c" * 64}]}
    p.update(over)
    return p


def _part(payload: dict, synthetic: bool = True, **over) -> dict:
    a = {**_art("N6P-PRJ-D", "COMMERCIAL_PROPOSAL", payload, "COMMERCIAL"), "source_id": "SRC-TENDER",
         "synthetic": synthetic, "release_stage": "CONCEPT", "source_artifact_ids": ["FIN-1@A"]}
    a.update(over)
    a["source_sha256"] = sha256_hex(canonical_json(a["payload"]))
    return a


def test_proposal_passes_and_is_routed_to_no_node(cpr):
    res = cpr.evaluate(_part(_proposal()))
    assert res["decision"]["decision"] == "PASS", res["decision"]["explanation"]
    assert res["decision"]["allowed_destinations"] == []
    asked = cpr.evaluate(_part(_proposal(), artifact_id="N6P-2"), requested_destinations=["N6", "N7"])
    assert asked["decision"]["allowed_destinations"] == []                           # never an external route


@pytest.mark.parametrize("over, code", [
    ({"proposal_scope": "Final bid"}, "NONBINDING_PROPOSAL_REQUIRED"),
    ({"data_label": "real tender"}, "SYNTHETIC_TENDER_REQUIRED"),
    ({"bid_recommendation": "REWORK"}, "PROPOSAL_STATE_NOT_READY"),
    ({"approved_by": "co"}, "SEPARATION_OF_DUTIES"),
    ({"mandatory_verified": 1}, "MANDATORY_EVIDENCE_OPEN"),
    ({"documents_prepared": 2}, "MANDATORY_EVIDENCE_OPEN"),
    ({"revenue": "2900"}, "PROPOSAL_RECOMPUTE_MISMATCH"),
    ({"contribution_margin_pct": "40"}, "PROPOSAL_RECOMPUTE_MISMATCH"),
    ({"security_exposure": "200"}, "PROPOSAL_RECOMPUTE_MISMATCH"),
    ({"cash_headroom": "900"}, "PROPOSAL_RECOMPUTE_MISMATCH"),
    ({"cash_min_balance": "600", "cash_headroom": "100"}, "CASH_EXPOSURE_BREACH"),
    ({"min_margin_policy_pct": "50"}, "MARGIN_BELOW_POLICY"),
    ({"cost_basis_ref": "FIN-404@A"}, "PROPOSAL_INPUT_UNLOCKED"),
    ({"project_cost": "1900.00", "contribution_margin_pct": str(contribution_margin_pct(D("3000"), D("1900")))},
     "PROPOSAL_INPUT_UNLOCKED"),
])
def test_proposal_policies_block(cpr, over, code):
    res = cpr.evaluate(_part(_proposal(**over)))
    assert code in codes(res) and res["decision"]["decision"] == "BLOCK", res["decision"]


def test_binding_or_submitted_proposals_are_rejected_by_the_contract(cpr):
    for bad in ({"binding": True}, {"external_submission": "SUBMITTED"}, {"data_origin": "PRODUCTION"}):
        res = cpr.evaluate(_part(_proposal(**bad), artifact_id="N6P-X"))
        assert res["decision"]["decision"] in ("REWORK", "BLOCK"), bad


def test_real_tender_data_is_refused(cpr):
    res = cpr.evaluate(_part(_proposal(), synthetic=False, release_stage="CONCEPT", artifact_id="N6P-R"))
    assert res["decision"]["decision"] == "BLOCK"
    assert {"SYNTHETIC_TENDER_REQUIRED"} <= codes(res)
