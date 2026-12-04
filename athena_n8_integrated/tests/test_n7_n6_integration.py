"""N7 ↔ N6: the versioned, nonbinding handoff; N6 prices on N7's adjusted project cost when a reviewed
dossier is live; stale reviews (newer assessment, BOM / costing revision, rights revocation, terms
revision) are rejected; N7 cost changes after an N6 assessment require a controlled reassessment."""
from __future__ import annotations

from decimal import Decimal as D

from n7_support import FIN_ART, PID


def _code(r):
    return r.json()["detail"]["code"]


def test_cost_change_after_n6_assessment_requires_controlled_reassessment(flow7):
    f = flow7
    f.finance_ready()
    f.approved()
    first = f.n6_assess()
    assert first["cost_basis"] == "N7_REVIEWED_DOSSIER" and D(first["project_cost"]) == D("3311.70")
    # N7 costs change: a new case with a higher contingency
    b = f.analyze(f.case("CASE-2", contingency_rate="0.08"))
    assert b["state"] == "INTERNAL_FINANCE_DRAFT_READY"
    view = f.c.get(f"/v1/n6/projects/{PID}/commercial", "co").json()
    assert view["live_status"] == "REASSESSMENT_REQUIRED"
    assert any("N7" in x for x in view["reassessment_reasons"])
    assert any(e["status"] == "REASSESSMENT_REQUIRED" and e["trigger"] == "N7_COSTS_CHANGED" for e in view["events"])
    h = f.c.get(f"/v1/n7/projects/{PID}/handoff", "co").json()
    assert h["status"] == "STALE" and any("superseded" in x for x in h["current"]["stale_reasons"])
    assert h["n6"]["live_status"] == "REASSESSMENT_REQUIRED"
    # N6 cannot rely on the stale dossier
    pending = f.n6_assess()
    assert pending["cost_basis"] == "N7_REVIEW_PENDING" and pending["project_cost"] is None
    # review the new assessment → dossier version 2 (revision B); controlled reassessment restores readiness
    rv = f.fin_review(b["assessment_sha256"])
    assert rv.status_code == 201 and rv.json()["dossier"]["revision"] == "B"
    h = f.c.get(f"/v1/n7/projects/{PID}/handoff", "co").json()
    assert h["status"] == "LIVE" and h["current"]["version"] == 2 and len(h["history"]) == 2
    again = f.n6_assess()
    assert again["cost_basis"] == "N7_REVIEWED_DOSSIER" and again["cost_source"]["artifact"] == f"{FIN_ART}@B"
    assert D(again["project_cost"]) == D(b["cost"]["revised_cost"]) and again["supersedes"] == pending["assessment_id"]
    assert f.c.get(f"/v1/n6/projects/{PID}/commercial", "co").json()["live_status"] == "COMMERCIAL_REVIEW_READY"


def test_review_of_a_superseded_assessment_is_stale(flow7):
    f = flow7
    f.finance_ready()
    a = f.analyze(f.case("CASE-1"))
    f.analyze(f.case("CASE-2", contingency_rate="0.06"))
    r = f.fin_review(a["assessment_sha256"])
    assert r.status_code == 409 and _code(r) == "STALE_REVIEW"


def test_bom_revision_change_rejects_the_stale_review(flow7):
    f = flow7
    f.finance_ready()
    a = f.analyze(f.case("CASE-1"))
    assert f.rerelease("C").status_code == 201                        # N3 releases design revision C
    st = f.c.get(f"/v1/n7/projects/{PID}/assessment", "aud").json()
    assert st["live_status"] == "STALE" and any("N5 handoff BLOCKED" in x for x in st["stale_reasons"])
    r = f.fin_review(a["assessment_sha256"])
    assert r.status_code == 409 and _code(r) == "STALE_REVIEW" and "N5" in r.json()["detail"]["message"]


def test_rights_revocation_after_release_makes_the_dossier_stale(flow7):
    f = flow7
    f.finance_ready()
    f.approved()
    f.n6_assess()
    assert f.c.post("/v1/sources/acme/SRC-QUOTES/approve", "rita",
                    json={"decision": "REVOKED", "reason": "supplier withdrew consent"}).status_code == 200
    h = f.c.get(f"/v1/n7/projects/{PID}/handoff", "co").json()
    assert h["status"] == "STALE" and any("SRC-QUOTES" in x for x in h["current"]["stale_reasons"])
    view = f.c.get(f"/v1/n6/projects/{PID}/commercial", "co").json()
    assert view["live_status"] == "REASSESSMENT_REQUIRED"
    rep = f.c.get(f"/v1/n7/projects/{PID}/report", "aud").json()
    assert any(e["status"] == "N5_BLOCKED" for e in rep["audit_trail"])
    assert f.n6_assess()["cost_basis"] == "N7_REVIEW_PENDING"


def test_terms_revision_after_review_requires_new_finance_case(flow7):
    f = flow7
    f.finance_ready()
    f.approved()
    f.n6_assess()
    v2 = f.terms(unit_price="520", receipts=[{"movement_id": "R-ADV", "date": "2027-01-10", "amount": "1560",
                                              "milestone": "ADVANCE"},
                                             {"movement_id": "R-DEL", "date": "2027-03-15", "amount": "3640",
                                              "milestone": "ON_DELIVERY"}])
    assert v2["version"] == 2
    h = f.c.get(f"/v1/n7/projects/{PID}/handoff", "co").json()
    assert h["status"] == "STALE" and any("terms" in x for x in h["current"]["stale_reasons"])
    assert f.c.get(f"/v1/n6/projects/{PID}/commercial", "co").json()["live_status"] == "REASSESSMENT_REQUIRED"
    a, _ = f.approved(ref="CASE-V2", version=2)
    n6 = f.n6_assess()
    assert n6["status"] == "COMMERCIAL_REVIEW_READY" and n6["terms_version"] == 2
    assert D(n6["revenue"]) == D("5200") and D(a["cost"]["revenue"]) == D("5200")


def test_price_below_floor_is_flagged_by_n6(flow7):
    f = flow7
    f.finance_ready()
    f.terms(unit_price="430", receipts=[{"movement_id": "R-1", "date": "2027-01-10", "amount": "1290",
                                         "milestone": "ADVANCE"},
                                        {"movement_id": "R-2", "date": "2027-03-15", "amount": "3010",
                                         "milestone": "ON_DELIVERY"}])
    funding = {**f.case()["funding"], "opening_cash": "3000"}            # smaller advance → more simulated cash
    a, _ = f.approved(version=2, funding=funding)
    assert D(a["cost"]["contribution_margin_pct"]) > 15                # N7 policy passes …
    n6 = f.n6_assess()
    assert n6["status"] == "PRICE_BELOW_FLOOR" and D(n6["price_headroom_unit"]) == D("-11.56")   # … floor 441.56
    tighter = f.n6_assess(target_margin="0.10")
    assert tighter["status"] == "COMMERCIAL_REVIEW_READY" and D(tighter["p_min_unit"]) == D("367.97")


def test_n6_cost_basis_ladder_and_no_bid_release(flow7):
    f = flow7
    f.finance_ready()
    none = f.n6_assess()
    assert none["cost_basis"] == "NO_COST_BASIS" and none["status"] == "NO_COST_BASIS" and none["binding"] is False
    for path in (f"/v1/n6/projects/{PID}/bids", f"/v1/n6/projects/{PID}/release", "/v1/n6/tenders"):
        assert f.c.post(path, "co", json={}).status_code in (404, 405)
    r = f.c.post(f"/v1/n6/projects/{PID}/assess", "fan", json={"terms_id": "N6T-PSU"})
    assert r.status_code == 403
    assert f.c.post("/v1/n6/terms", "fan", json={}).status_code in (403, 422)


def test_finance_dossier_is_not_routable_beyond_n6(flow7):
    f = flow7
    f.finance_ready()
    _, rv = f.approved()
    d = rv["dossier"]
    ap = f.c.post("/v1/approvals", "fap2", json={"artifact_id": FIN_ART, "exact_revision": d["revision"],
                                                 "scope": "RELEASE", "decision": "APPROVED",
                                                 "reason": "try to route the dossier to procurement"})
    assert ap.status_code == 200, ap.text
    r = f.c.post("/v1/handoffs/release", "fap2", json={"artifact_id": FIN_ART, "revision": d["revision"],
                                                       "source_node": "N7", "target_nodes": ["N5"],
                                                       "approval_id": ap.json()["approval_event"]["approval_id"]})
    assert r.status_code == 409 and _code(r) == "DESTINATION_NOT_ALLOWED", r.text
