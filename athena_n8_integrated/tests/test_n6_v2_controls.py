"""N6 v2 — Commercial Intelligence & Government Tender Execution controls.

Amendment consistency, clause-by-clause compliance, evidence completeness and deadlines, N7-integrated
margin and security / cash exposure, non-mutating pricing sensitivity, SHA-256 hash locking, independent
internal review and the version-locked, nonbinding bid-package export. Every tender, declaration,
evidence item and approval is SYNTHETIC test data; nothing reaches a portal.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DatabaseError

from app.config import Settings
from app.errors import N0Error
from app.main import create_app
from app.n1.config import N1Settings
from app.n6 import tender_engine as te
from app.n6.commercial import CommercialService, N6CommercialAssessment, assessment_hash
from app.n6.tender import N6_TENDER_TABLES
from app.n6.tender_models import N6_V2_SCHEMAS
from app.rules import canonical_json, sha256_hex
from conftest import ISSUER, ROOT, SECRET, N1
from n5_support import days, iso
from n6_support import SOURCE, N6Flow, clause, document, err, fcodes, fsha
from n7_support import FIN_ART, PID

SCENARIOS = [{"scenario_id": "S1", "label": "10 % discount", "price_discount_pct": "10"},
             {"scenario_id": "S2", "label": "15 % cost increase", "cost_increase_pct": "15"},
             {"scenario_id": "S3", "label": "+10 pp security", "additional_security_pct": "10"}]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """One N0 → N7 reviewed dossier per module (the N2 → N7 chain is slow). Mechanics tests use scratch
    projects without a cost basis; the commercial / review / package path runs once on PID (``packaged``)."""
    from n3_support import n3_settings
    from app.n4.config import N4Settings
    from app.n5.config import N5Settings
    from app.n7.config import N7Settings
    d = tmp_path_factory.mktemp("n6v2")
    settings = Settings(database_url=f"sqlite:///{d}/n6.db", storage_root=str(d / "objects"), tokens={},
                        jwt_secret=SECRET, jwt_issuer=ISSUER)
    app = create_app(settings, n1_settings=N1Settings(), n3_settings=n3_settings(d / "jobs"), n4_settings=N4Settings(),
                     n5_settings=N5Settings(), n7_settings=N7Settings())
    f = N6Flow(N1(TestClient(app), app))
    f.tender_ready()
    yield f
    app.state.n3.worker.shutdown()


# ==============================================================================================
# pure engine
# ==============================================================================================
def _intake(**over) -> dict:
    body = {"tender_id": "T", "bid_due_at": "2027-02-01T00:00:00Z", "prep_buffer_days": 3, "quantity": 10,
            "performance_security_pct": "5", "emd_amount": "200",
            "clauses": [clause("C1", docs=["D1"]), clause("C2", requirement="PREFERRED")],
            "required_documents": [document("D1", links=["C1"])]}
    body.update(over)
    return body


def test_engine_amendments_are_sequenced_hash_bound_and_consistent():
    base = _intake()
    sha = te.revision_sha("T", 0, base, {}, [])
    am = {"amendment_no": 1, "base_revision_sha256": sha, "issued_at": "2027-01-10T00:00:00Z",
          "changes": [{"op": "MODIFY_CLAUSE", "clause": clause("C2", requirement="MANDATORY")},
                      {"op": "EXTEND_DEADLINE", "bid_due_at": "2027-02-10T00:00:00Z"}]}
    new, changed = te.apply_amendment(base, {}, [], 0, sha, am)
    assert changed == {"C2": 1} and new["bid_due_at"] == "2027-02-10T00:00:00Z"
    assert base["clauses"][1]["requirement"] == "PREFERRED"                       # input never mutated
    assert te.revision_sha("T", 1, new, changed, [am]) != sha
    bad = [({"amendment_no": 2}, "AMENDMENT_SEQUENCE"), ({"base_revision_sha256": "0" * 64}, "AMENDMENT_BASE_MISMATCH"),
           ({"issued_at": "2027-02-01T00:00:00Z"}, "AMENDMENT_INCONSISTENT"),
           ({"changes": [{"op": "EXTEND_DEADLINE", "bid_due_at": "2027-01-20T00:00:00Z"}]}, "AMENDMENT_INCONSISTENT"),
           ({"changes": [{"op": "ADD_CLAUSE", "clause": clause("C1")}]}, "AMENDMENT_INCONSISTENT"),
           ({"changes": [{"op": "REMOVE_CLAUSE", "clause_id": "C9"}]}, "AMENDMENT_INCONSISTENT"),
           ({"changes": [{"op": "REMOVE_DOCUMENT", "doc_id": "D1"}]}, "TENDER_INCONSISTENT"),
           ({"changes": [{"op": "REMOVE_CLAUSE", "clause_id": "C1"}]}, "TENDER_INCONSISTENT"),
           ({"changes": [{"op": "CHANGE_SECURITY"}]}, "AMENDMENT_INCONSISTENT")]
    for over, code in bad:
        with pytest.raises(te.AmendmentError) as e:
            te.apply_amendment(base, {}, [], 0, sha, {**am, **over})
        assert e.value.code == code, over
    with pytest.raises(te.AmendmentError, match="before the previous"):
        te.apply_amendment(new, changed, [am], 1, "x", {**am, "amendment_no": 2, "base_revision_sha256": "x",
                                                        "issued_at": "2027-01-09T00:00:00Z"})


def test_engine_deadlines_and_decision_precedence():
    m = te.matrix(_intake(), {}, [], lambda ref: (True, "ok"))
    due = datetime(2027, 2, 1, tzinfo=timezone.utc)
    early = fcodes(te.compliance_findings(_intake(), m, due - timedelta(days=10)))
    assert {"MANDATORY_CLAUSE_UNCLAIMED", "REQUIRED_DOCUMENT_MISSING", "PREFERRED_CLAUSE_GAP"} <= early
    assert not early & {"PREPARATION_DEADLINE_AT_RISK", "BID_DEADLINE_PASSED"}
    assert "PREPARATION_DEADLINE_AT_RISK" in fcodes(te.compliance_findings(_intake(), m, due - timedelta(days=3)))
    late = te.compliance_findings(_intake(), m, due)
    assert "BID_DEADLINE_PASSED" in fcodes(late, "BLOCK")
    assert te.decide(late) == "NO_BID"
    assert te.decide([te.finding("PREFERRED_CLAUSE_GAP", "x"), te.finding("REQUIRED_DOCUMENT_MISSING", "x")]) == "REWORK"
    assert te.decide([te.finding("SYNTHETIC_TENDER", "x")]) == "BID_CANDIDATE_FOR_INTERNAL_REVIEW"


def _ctx(**over) -> dict:
    c = {"cost_basis": "N7_REVIEWED_DOSSIER", "project_cost": "4750.00", "unit_price": "1000", "quantity": 10,
         "min_margin_policy_pct": "15", "target_margin": "0.25", "cash_min_balance": "2750.00", "cash_buffer": "500"}
    c.update(over)
    return c


def test_engine_commercial_risk_margin_floor_and_security_exposure():
    risk, f = te.commercial_risk(_intake(), _ctx())
    assert (risk["revenue"], risk["contribution_margin_pct"], risk["p_min_unit"]) == ("10000", "52.5000", "633.34")
    assert (risk["security_exposure"], risk["cash_headroom"], risk["exposure_within_headroom"]) == \
        ("700.00", "2250.00", True)
    assert f == []
    _, f = te.commercial_risk(_intake(), _ctx(unit_price="550"))                   # 5500 vs 4750 → 13.6364 %
    assert {"MARGIN_BELOW_POLICY", "PRICE_BELOW_FLOOR"} <= fcodes(f) and "MARGIN_BELOW_POLICY" in fcodes(f, "BLOCK")
    _, f = te.commercial_risk(_intake(performance_security_pct="25"), _ctx())       # 2500 + 200 > 2250
    assert fcodes(f, "BLOCK") == {"CASH_EXPOSURE_EXCEEDS_HEADROOM"}
    _, f = te.commercial_risk(_intake(quantity=12), _ctx())
    assert fcodes(f) == {"TERMS_QUANTITY_MISMATCH"}
    risk, f = te.commercial_risk(_intake(), _ctx(cost_basis="N5_BASIC_SNAPSHOT"))
    assert fcodes(f, "REWORK") == {"N7_COST_BASIS_REQUIRED"} and risk["contribution_margin_pct"] is None


def test_engine_pricing_sensitivity_is_exact_and_never_touches_the_base():
    risk, _ = te.commercial_risk(_intake(), _ctx())
    before = json.dumps(risk, sort_keys=True)
    out = {s["scenario_id"]: s for s in te.sensitivity(risk, SCENARIOS + [
        {"scenario_id": "S4", "label": "+20 pp security", "additional_security_pct": "20"},
        {"scenario_id": "S5", "label": "deep discount", "price_discount_pct": "50", "cost_increase_pct": "0",
         "additional_security_pct": "0"}])}
    assert json.dumps(risk, sort_keys=True) == before
    assert (out["S1"]["revenue"], out["S1"]["contribution_margin_pct"], out["S1"]["unit_price"]) == \
        ("9000.00", "47.2222", "900.00")
    assert (out["S2"]["project_cost"], out["S2"]["contribution_margin_pct"]) == ("5462.50", "45.3750")
    assert (out["S3"]["security_exposure"], out["S3"]["screen"]) == ("1700.00", "WITHIN_POLICY")
    assert out["S4"]["security_exposure"] == "2700.00" and out["S4"]["breaches"] == ["CASH_EXPOSURE_EXCEEDS_HEADROOM"]
    assert out["S5"]["screen"] == "BREACHES_POLICY" and "PRICE_BELOW_FLOOR" in out["S5"]["breaches"]
    assert out["S1"]["margin_delta_pct"] == "-5.2778"


# ==============================================================================================
# N6.1 intake and amendments (scratch projects, no cost basis)
# ==============================================================================================
def test_tender_intake_is_synthetic_sourced_consistent_and_upstream_linked(env):
    f, pid = env, "PRJ-INTAKE"
    tid = f.side_terms(pid)
    body = lambda **o: f.tender_body(**{"tender_id": "TND-INTAKE", "terms_id": tid, **o})   # noqa: E731
    for src, code in (("SRC-TENDER-REAL", "TENDER_SOURCE_INVALID"), ("SRC-TENDER-FIN", "TENDER_SOURCE_INVALID"),
                      ("SRC-TENDER-NEW", "TENDER_SOURCE_INVALID"), ("SRC-NOPE", "TENDER_SOURCE_INVALID")):
        r = f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(source={"source_id": src,
                                                                              "document_sha256": fsha("n")}))
        assert r.status_code == 409 and err(r) == code, src
    assert "synthetic tenders only" in f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(
        source={"source_id": "SRC-TENDER-REAL", "document_sha256": fsha("n")})).json()["detail"]["message"]
    for over in ({"data_origin": "REAL"}, {"source": {"source_id": SOURCE, "document_sha256": fsha("n"),
                                                      "portal_connection": "GEM"}},
                 {"clauses": [clause("C1"), clause("C1")]}, {"performance_security_pct": "40"}):
        assert f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(**over)).status_code == 422, over
    r = f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(bid_due_at=iso(days(-1))))
    assert r.status_code == 422 and err(r) == "DEADLINE_IN_PAST"
    r = f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(terms_id="N6T-PSU"))
    assert r.status_code == 409 and err(r) == "PROJECT_MISMATCH"
    r = f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(clauses=[clause("C1", docs=["DOC-NOPE"])]))
    assert r.status_code == 422 and err(r) == "TENDER_INCONSISTENT"
    for ref in ("NOPE-1@A", f"{f.bom_ref}#R-002", f"{f.prd_ref}#R-999"):
        r = f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(clauses=[clause("C1", upstream_ref=ref)],
                                                                      required_documents=[]))
        assert r.status_code == 422 and err(r) == "UPSTREAM_REF_INVALID", ref
    r = f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(opportunity_ref=f.bom_ref))
    assert r.status_code == 409 and err(r) == "OPPORTUNITY_REF_INVALID"
    r = f.c.post(f"/v1/n6/projects/{pid}/tender", "cap", json=body())
    assert r.status_code == 403
    t0 = f.tender_intake(body(opportunity_ref=f.opportunity), pid=pid)
    assert t0["revision"] == 0 and t0["intake"]["data_origin"] == "SYNTHETIC" and "SYNTHETIC TENDER" in t0["data_label"]
    assert t0["intake"]["source"]["portal_connection"] == "NONE" and t0["recorded_by"] == "co"
    assert t0["revision_sha256"] == te.revision_sha("TND-INTAKE", 0, t0["intake"], {}, [])
    r = f.c.post(f"/v1/n6/projects/{pid}/tender", "co", json=body(tender_id="TND-INTAKE-2"))
    assert r.status_code == 409 and err(r) == "TENDER_EXISTS"
    r = f.c.post("/v1/n6/projects/PRJ-OTHER/tender", "co", json=body())
    assert r.status_code == 409 and err(r) == "PROJECT_MISMATCH"
    view = f.c.get(f"/v1/n6/projects/{pid}/tender", "fan").json()                      # finance readers may read
    assert view["data_origin"] == "SYNTHETIC" and "No GeM / CPPP" in view["portal"]
    assert f.c.get(f"/v1/n6/projects/{pid}/tender", "pan").status_code == 403


def test_amendment_consistency_and_revision_history(env):
    f, pid = env, "PRJ-AMEND"
    t0 = f.tender_intake(f.tender_body("TND-AMEND", terms_id=f.side_terms(pid)), pid=pid)
    s0 = t0["revision_sha256"]
    for kw, status, code in (
            ({"base_sha": "0" * 64}, 409, "AMENDMENT_BASE_MISMATCH"), ({"no": 2}, 409, "AMENDMENT_SEQUENCE"),
            ({"changes": [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(10))}]}, 422, "AMENDMENT_INCONSISTENT"),
            ({"changes": [{"op": "ADD_CLAUSE", "clause": clause("CL-DEL")}]}, 422, "AMENDMENT_INCONSISTENT"),
            ({"changes": [{"op": "REMOVE_CLAUSE", "clause_id": "CL-NOPE"}]}, 422, "AMENDMENT_INCONSISTENT"),
            ({"changes": [{"op": "REMOVE_DOCUMENT", "doc_id": "DOC-TCS"}]}, 422, "TENDER_INCONSISTENT"),
            ({"changes": [{"op": "CHANGE_SECURITY"}]}, 422, "AMENDMENT_INCONSISTENT"),
            ({"issued": 40}, 422, "AMENDMENT_INCONSISTENT"),
            ({"changes": [{"op": "ADD_CLAUSE", "clause": clause("CL-NEW", upstream_ref="NOPE@A")}]}, 422,
             "UPSTREAM_REF_INVALID")):
        args = {"base_sha": s0, "changes": [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(35))}], **kw}
        r = f.amend(args.pop("base_sha"), args.pop("changes"), pid=pid, expect=status, **args)
        assert r["detail"]["code"] == code, kw
    assert f.amend(s0, [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(35))}], pid=pid, who="cap",
                   expect=403)["detail"]["code"] == "ROLE_REQUIRED"
    t1 = f.amend(s0, [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(35))},
                      {"op": "ADD_DOCUMENT", "document": document("DOC-OEM", "OEM_AUTHORIZATION", ["CL-DEL"])},
                      {"op": "MODIFY_CLAUSE", "clause": clause("CL-DEL", "DELIVERY", "PREFERRED", docs=["DOC-OEM"])}],
                 pid=pid)
    assert t1["revision"] == 1 and t1["revision_sha256"] != s0 and t1["clause_changed_in"] == {"CL-DEL": 1}
    assert t1["intake"]["bid_due_at"].startswith(iso(days(35))[:19]) and len(t1["amendments"]) == 1
    assert {d["doc_id"] for d in t1["intake"]["required_documents"]} == {"DOC-TCS", "DOC-PRICE", "DOC-EMD", "DOC-OEM"}
    r = f.amend(s0, [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(40))}], no=2, pid=pid, expect=409)
    assert r["detail"]["code"] == "AMENDMENT_BASE_MISMATCH"                             # r0 hash after r1
    r = f.amend(t1["revision_sha256"], [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(40))}], no=2, pid=pid,
                issued=-1, expect=422)
    assert "before the previous amendment" in r["detail"]["message"]
    t2 = f.amend(t1["revision_sha256"], [{"op": "CHANGE_SECURITY", "emd_amount": "300"}], no=2, pid=pid)
    view = f.c.get(f"/v1/n6/projects/{pid}/tender", "co").json()
    assert [r["revision"] for r in view["revisions"]] == [0, 1, 2]
    assert view["tender"]["revision_sha256"] == t2["revision_sha256"] and view["tender"]["intake"]["emd_amount"] == "300"


# ==============================================================================================
# N6.2 / N6.3 compliance matrix, evidence and deadlines
# ==============================================================================================
def test_clause_compliance_matrix_owner_verification_and_staleness(env):
    f, pid = env, "PRJ-MATRIX"
    body = f.tender_body("TND-MATRIX", terms_id=f.side_terms(pid))
    body["clauses"].append(clause("CL-SELF", "LEGAL", owner="dualc"))
    t0 = f.tender_intake(body, pid=pid)
    sha = t0["revision_sha256"]
    m = f.matrix(pid)
    assert m["summary"] == {"mandatory": 3, "mandatory_verified": 0, "preferred": 1, "preferred_met": 0,
                            "required_documents": 3, "documents_prepared": 0, "outstanding_issues": 9}
    assert {r["evidence_status"] for r in m["clauses"]} == {"MISSING"}
    assert {"MANDATORY_CLAUSE_UNCLAIMED", "REQUIRED_DOCUMENT_MISSING"} <= fcodes(m["findings"], "REWORK")
    assert m["matrix_sha256"] == sha256_hex(canonical_json({k: m[k] for k in ("clauses", "documents", "summary")}))
    # hash lock, roles, unknown ids, contract
    assert err(f.c.post(f"/v1/n6/projects/{pid}/compliance-matrix", "co", json={
        "tender_revision_sha256": "0" * 64, "claims": f.full_claims()})) == "TENDER_REVISION_STALE"
    assert f.evidence(sha, pid, "cap", claims=f.full_claims(), expect=403)["detail"]["code"] == "ROLE_REQUIRED"
    assert f.evidence(sha, pid, claims=[{"clause_id": "CL-X", "position": "COMPLIES"}],
                      expect=422)["detail"]["code"] == "UNKNOWN_CLAUSE"
    assert f.evidence(sha, pid, documents=[{"doc_id": "DOC-X", "status": "PENDING"}],
                      expect=422)["detail"]["code"] == "UNKNOWN_DOCUMENT"
    f.evidence(sha, pid, documents=[{"doc_id": "DOC-TCS", "status": "PREPARED"}], expect=422)   # no file hash
    f.evidence(sha, pid, claims=[{"clause_id": "CL-TECH", "position": "COMPLIES", "synthetic": False}], expect=422)
    assert f.evidence(sha, pid, "cap", checks=f.checks("CL-TECH"), expect=409)["detail"]["code"] == "NOTHING_TO_CHECK"
    # weak claims: no declaration, unresolved evidence, partial
    m = f.evidence(sha, pid, claims=[
        {"clause_id": "CL-ELIG", "position": "COMPLIES", "evidence_refs": ["DOC:DOC-EMD"]},
        {"clause_id": "CL-TECH", "position": "COMPLIES", "evidence_refs": ["NOPE-1@A", "DOC:DOC-NOPE"]},
        {"clause_id": "CL-DEL", "position": "PARTIAL"},
        {"clause_id": "CL-SELF", "position": "DOES_NOT_COMPLY"}])
    rows = {r["clause_id"]: r for r in m["clauses"]}
    assert rows["CL-ELIG"]["evidence_status"] == "CLAIMED" and rows["CL-ELIG"]["unresolved_evidence"] == \
        ["DOC:DOC-EMD: document is PENDING"]
    assert len(rows["CL-TECH"]["unresolved_evidence"]) == 2 and rows["CL-DEL"]["evidence_status"] == "PARTIAL"
    assert rows["CL-SELF"]["evidence_status"] == "NON_COMPLIANT" and rows["CL-ELIG"]["claim"]["claimed_by"] == "co"
    assert {"ELIGIBILITY_DECLARATION_MISSING", "CLAUSE_EVIDENCE_UNRESOLVED", "MANDATORY_CLAUSE_UNVERIFIED"} <= \
        fcodes(m["findings"], "REWORK")
    assert "MANDATORY_CLAUSE_NOT_MET" in fcodes(m["findings"], "BLOCK")
    assert "PREFERRED_CLAUSE_GAP" in fcodes(m["findings"], "INFO")
    # owner verification: only the reviewer_owner, never the claimant
    assert f.evidence(sha, pid, "cap2", checks=f.checks("CL-ELIG"), expect=403)["detail"]["code"] == "NOT_CLAUSE_OWNER"
    f.evidence(sha, pid, "dualc", claims=[{"clause_id": "CL-SELF", "position": "COMPLIES",
                                           "evidence_refs": [f.bom_ref]}])
    assert f.evidence(sha, pid, "dualc", checks=f.checks("CL-SELF"),
                      expect=403)["detail"]["code"] == "SEPARATION_OF_DUTIES"
    assert f.evidence(sha, pid, "co", claims=[f.full_claims()[0]], checks=f.checks("CL-ELIG"),
                      expect=403)["detail"]["code"] == "NOT_CLAUSE_OWNER"
    # complete the evidence, then verify
    f.evidence(sha, pid, claims=f.full_claims(), documents=f.all_documents())
    m = f.evidence(sha, pid, "cap", checks=f.checks("CL-ELIG", "CL-TECH"))
    rows = {r["clause_id"]: r for r in m["clauses"]}
    assert rows["CL-ELIG"]["evidence_status"] == rows["CL-TECH"]["evidence_status"] == "VERIFIED"
    assert rows["CL-TECH"]["verified_by"] == "cap" and rows["CL-TECH"]["unresolved_evidence"] == []
    assert m["summary"]["mandatory_verified"] == 2 and m["summary"]["documents_prepared"] == 3
    f.evidence(sha, pid, claims=[{"clause_id": "CL-SELF", "position": "COMPLIES", "evidence_refs": [f.bom_ref]}])
    m = f.evidence(sha, pid, "dualc", checks=f.checks("CL-SELF", verified=False))
    self_row = {r["clause_id"]: r for r in m["clauses"]}["CL-SELF"]
    assert self_row["evidence_status"] == "CLAIMED" and "dualc did not verify" in " ".join(self_row["outstanding_issues"])
    # a new claim needs a new check
    m = f.evidence(sha, pid, claims=[f.full_claims()[0]])
    assert {r["clause_id"]: r for r in m["clauses"]}["CL-ELIG"]["evidence_status"] == "CLAIMED"
    m = f.evidence(sha, pid, "cap", checks=f.checks("CL-ELIG"))
    # an amendment that changes a clause makes its claim STALE (and unverifiable) until re-claimed
    t1 = f.amend(sha, [{"op": "MODIFY_CLAUSE", "clause": clause("CL-TECH", docs=["DOC-TCS"], text="24 V ± 1 %")}],
                 pid=pid)
    m = f.matrix(pid)
    rows = {r["clause_id"]: r for r in m["clauses"]}
    assert rows["CL-TECH"]["evidence_status"] == "STALE" and rows["CL-ELIG"]["evidence_status"] == "VERIFIED"
    assert "CLAIM_STALE_AFTER_AMENDMENT" in fcodes(m["findings"], "REWORK") and m["tender_revision"] == 1
    assert f.evidence(sha, pid, "cap", checks=f.checks("CL-TECH"), expect=409)["detail"]["code"] == \
        "TENDER_REVISION_STALE"
    s1 = t1["revision_sha256"]
    assert f.evidence(s1, pid, "cap", checks=f.checks("CL-TECH"), expect=409)["detail"]["code"] == "NOTHING_TO_CHECK"
    f.evidence(s1, pid, claims=[f.full_claims()[1]])
    m = f.evidence(s1, pid, "cap", checks=f.checks("CL-TECH"))
    assert {r["clause_id"]: r for r in m["clauses"]}["CL-TECH"]["evidence_status"] == "VERIFIED"


def test_bid_and_preparation_deadlines(env, monkeypatch):
    f, pid = env, "PRJ-DEADLINE"
    f.tender_intake(f.tender_body("TND-DEADLINE", terms_id=f.side_terms(pid), due=2), pid=pid)
    m = f.matrix(pid)
    assert "PREPARATION_DEADLINE_AT_RISK" in fcodes(m["findings"], "REWORK")
    a = f.tender_assess(pid=pid, terms_id=f"N6T-{pid}")
    assert a["bid_recommendation"] == "REWORK" and a["tender"]["deadlines"]["internal_deadline"] < \
        a["tender"]["deadlines"]["bid_due_at"]
    svc = f.c.app.state.n6t
    monkeypatch.setattr(svc, "clock", lambda: days(3))
    m = f.matrix(pid)
    assert "BID_DEADLINE_PASSED" in fcodes(m["findings"], "BLOCK")
    view = f.c.get(f"/v1/n6/projects/{pid}/commercial", "co").json()
    assert view["live_status"] == "REASSESSMENT_REQUIRED" and "the bid due date has passed" in \
        view["reassessment_reasons"]


def test_revoked_tender_source_forces_reassessment_and_no_bid(env):
    f, pid = env, "PRJ-REVOKE"
    f.c.source("SRC-TENDER-SYN2", permitted_use=("COMMERCIAL",), data_origin="SYNTHETIC", publisher="synthetic 2")
    body = f.tender_body("TND-REVOKE", terms_id=f.side_terms(pid))
    body["source"]["source_id"] = "SRC-TENDER-SYN2"
    t0 = f.tender_intake(body, pid=pid)
    f.tender_assess(pid=pid, terms_id=f"N6T-{pid}")
    r = f.c.post("/v1/sources/acme/SRC-TENDER-SYN2/approve", "rita",
                 json={"decision": "REVOKED", "reason": "synthetic rights withdrawn for the test"})
    assert r.status_code == 200, r.text
    view = f.c.get(f"/v1/n6/projects/{pid}/commercial", "co").json()
    assert view["live_status"] == "REASSESSMENT_REQUIRED"
    assert any(x.startswith("tender source revoked") for x in view["reassessment_reasons"])
    a = f.tender_assess(pid=pid, terms_id=f"N6T-{pid}")
    assert a["bid_recommendation"] == "NO_BID" and "TENDER_SOURCE_REVOKED" in fcodes(a["tender"]["findings"], "BLOCK")
    r = f.amend(t0["revision_sha256"], [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(35))}], pid=pid, expect=409)
    assert r["detail"]["code"] == "TENDER_SOURCE_INVALID"


def test_no_cost_basis_means_rework_no_sensitivity_and_no_package(env):
    f, pid = env, "PRJ-NOBASIS"
    t0 = f.tender_intake(f.tender_body("TND-NOBASIS", terms_id=f.side_terms(pid)), pid=pid)
    f.evidence(t0["revision_sha256"], pid, claims=f.full_claims(), documents=f.all_documents())
    f.evidence(t0["revision_sha256"], pid, "cap", checks=f.checks("CL-ELIG", "CL-TECH"))
    a = f.tender_assess(pid=pid, terms_id=f"N6T-{pid}")
    assert a["cost_basis"] == "NO_COST_BASIS" and a["bid_recommendation"] == "REWORK"
    assert fcodes(a["tender"]["findings"], "REWORK") == {"N7_COST_BASIS_REQUIRED"}
    r = f.sensitivity(SCENARIOS, pid=pid)
    assert r.status_code == 409 and err(r) == "N7_COST_BASIS_REQUIRED"
    r = f.tender_review(a["assessment_sha256"], t0["revision_sha256"], pid=pid)
    assert r.status_code == 409 and err(r) == "NOT_A_BID_CANDIDATE"
    r = f.tender_review(a["assessment_sha256"], t0["revision_sha256"], pid=pid, decision="REJECTED")
    assert r.status_code == 201 and r.json()["package"] is None and r.json()["approvals_synthetic"] is True
    r = f.bid_package(pid)
    assert r.status_code == 404 and err(r) == "NO_BID_PACKAGE"


# ==============================================================================================
# N6.4 – N6.6 on the reviewed N7 dossier: one ordered flow, recorded once
# ==============================================================================================
@pytest.fixture(scope="module")
def packaged(env):
    f, o = env, {}
    o["t0"] = t0 = f.tender_intake(f.tender_body(opportunity_ref=f.opportunity))
    o["a0"] = a0 = f.tender_assess()                                                       # no evidence yet → REWORK
    o["review_rework"] = f.tender_review(a0["assessment_sha256"], t0["revision_sha256"])
    o["t1"] = t1 = f.amend(t0["revision_sha256"], [{"op": "EXTEND_DEADLINE", "bid_due_at": iso(days(35))}])
    o["evidence_stale"] = f.evidence(t0["revision_sha256"], claims=f.full_claims(), expect=409)
    f.evidence(t1["revision_sha256"], claims=f.full_claims(), documents=f.all_documents())
    o["check_not_owner"] = f.evidence(t1["revision_sha256"], who="cap2", checks=f.checks("CL-ELIG"), expect=403)
    o["matrix"] = f.evidence(t1["revision_sha256"], who="cap", checks=f.checks("CL-ELIG", "CL-TECH"))
    o["review_amended"] = f.tender_review(a0["assessment_sha256"], t0["revision_sha256"])
    o["commercial_amended"] = f.c.get(f"/v1/n6/projects/{PID}/commercial", "co").json()
    o["a1"] = a1 = f.tender_assess(who="dualc")                                             # dualc prepared this one
    a_sha, t_sha = a1["assessment_sha256"], t1["revision_sha256"]
    o["review_superseded"] = f.tender_review(a0["assessment_sha256"], t_sha)
    o["review_self"] = f.tender_review(a_sha, t_sha, who="dualc")
    o["review_operator"] = f.tender_review(a_sha, t_sha, who="co")
    o["review_wrong_hash"] = f.tender_review("f" * 64, t_sha)
    o["review_wrong_tender"] = f.tender_review(a_sha, t0["revision_sha256"])
    o["terms_before"] = f.c.get("/v1/n6/terms/N6T-PSU", "co").json()
    o["sens"] = f.sensitivity(SCENARIOS, a_sha).json()
    o["sens_stale"] = f.sensitivity(SCENARIOS, "0" * 64)
    o["sens_finance"] = f.sensitivity(SCENARIOS, who="fan")
    o["terms_after"] = f.c.get("/v1/n6/terms/N6T-PSU", "co").json()
    o["commercial_after_sens"] = f.c.get(f"/v1/n6/projects/{PID}/commercial", "co").json()
    o["review"] = f.tender_review(a_sha, t_sha)
    o["review_dup"] = f.tender_review(a_sha, t_sha)
    o["bp1"] = f.bid_package(who="cap").json()
    o["n0_proposal"] = f.c.get(f"/v1/artifacts/N6P-{PID}", "aud").json()
    # post-package amendment: security 10 % → ₹500 + ₹200 = ₹700 > ₹506 headroom
    o["t2"] = t2 = f.amend(t_sha, [{"op": "CHANGE_SECURITY", "performance_security_pct": "10"}], no=2)
    o["bp_stale"] = f.bid_package().json()
    o["a2"] = a2 = f.tender_assess()
    o["review_no_bid"] = f.tender_review(a2["assessment_sha256"], t2["revision_sha256"])
    o["t3"] = t3 = f.amend(t2["revision_sha256"], [{"op": "CHANGE_SECURITY", "performance_security_pct": "5"}], no=3)
    o["a3"] = a3 = f.tender_assess()
    o["review_v2"] = f.tender_review(a3["assessment_sha256"], t3["revision_sha256"])
    o["bp2"] = f.bid_package(who="fap").json()
    return o


def test_commercial_risk_runs_on_the_live_n7_dossier(packaged):
    a0, a1 = packaged["a0"], packaged["a1"]
    assert a0["bid_recommendation"] == "REWORK" and a0["cost_basis"] == "N7_REVIEWED_DOSSIER"
    assert {"MANDATORY_CLAUSE_UNCLAIMED", "REQUIRED_DOCUMENT_MISSING"} <= fcodes(a0["tender"]["findings"], "REWORK")
    assert err(packaged["review_rework"]) == "NOT_A_BID_CANDIDATE"
    risk = a1["tender"]["commercial_risk"]
    assert (risk["project_cost"], risk["revenue"], risk["contribution_margin_pct"]) == ("3311.70", "5000", "33.7660")
    assert (risk["min_margin_policy_pct"], risk["p_min_unit"]) == ("15", "441.56")
    assert (risk["security_exposure"], risk["cash_min_balance"], risk["cash_headroom"]) == ("450.00", "1006.00", "506.00")
    assert risk["exposure_within_headroom"] is True and a1["tender"]["cost_basis_ref"] == f"{FIN_ART}@A"
    assert a1["bid_recommendation"] == "BID_CANDIDATE_FOR_INTERNAL_REVIEW" and a1["status"] == "COMMERCIAL_REVIEW_READY"
    assert fcodes(a1["tender"]["findings"], "BLOCK") == fcodes(a1["tender"]["findings"], "REWORK") == set()
    assert {"SYNTHETIC_TENDER", "NO_EXTERNAL_SUBMISSION"} <= fcodes(a1["tender"]["findings"], "INFO")
    a2 = packaged["a2"]
    assert a2["bid_recommendation"] == "NO_BID"
    assert "CASH_EXPOSURE_EXCEEDS_HEADROOM" in fcodes(a2["tender"]["findings"], "BLOCK")
    assert a2["tender"]["commercial_risk"]["security_exposure"] == "700.00"
    assert err(packaged["review_no_bid"]) == "NOT_A_BID_CANDIDATE"


def test_pricing_sensitivity_never_mutates_the_quotation(packaged):
    s, a1 = packaged["sens"], packaged["a1"]
    out = {x["scenario_id"]: x for x in s["scenarios"]}
    assert (out["S1"]["contribution_margin_pct"], out["S1"]["screen"]) == ("26.4067", "WITHIN_POLICY")
    assert (out["S2"]["project_cost"], out["S2"]["contribution_margin_pct"]) == ("3808.46", "23.8308")
    assert out["S2"]["breaches"] == ["PRICE_BELOW_FLOOR"] and out["S2"]["price_floor_unit"] == "507.80"
    assert (out["S3"]["security_exposure"], out["S3"]["breaches"]) == ("950.00", ["CASH_EXPOSURE_EXCEEDS_HEADROOM"])
    assert s["non_mutating"] is True and s["base_unchanged"] is True
    assert s["assessment_sha256"] == a1["assessment_sha256"] and s["base_quotation"]["unit_price"] == "500"
    assert s["run_sha256"] == sha256_hex(canonical_json({k: v for k, v in s.items() if k != "run_sha256"}))
    assert packaged["terms_before"] == packaged["terms_after"] and packaged["terms_after"]["version"] == 1
    assert packaged["commercial_after_sens"]["assessment"]["assessment_sha256"] == a1["assessment_sha256"]
    assert err(packaged["sens_stale"]) == "STALE_ASSESSMENT" and packaged["sens_finance"].status_code == 403


def test_hash_locking_of_assessment_and_source_revisions(packaged):
    a1, t1 = packaged["a1"], packaged["t1"]
    rec = N6CommercialAssessment.model_validate(a1)
    assert assessment_hash(rec) == a1["assessment_sha256"]
    CommercialService.verify(rec)
    with pytest.raises(N0Error) as e:
        CommercialService.verify(rec.model_copy(update={"unit_price": D("400")}))
    assert e.value.code == "ASSESSMENT_INTEGRITY"
    src = a1["source_revisions"]
    assert src["tender"]["sha256"] == t1["revision_sha256"] and src["terms"]["ref"] == "N6T-PSU@1"
    assert src["cost_basis"]["artifact"] == f"{FIN_ART}@A" and len(src["cost_basis"]["payload_sha256"]) == 64
    assert src["tender"]["compliance_matrix_sha256"] == packaged["matrix"]["matrix_sha256"]
    assert err(packaged["evidence_stale"]) == "TENDER_REVISION_STALE"
    assert err(packaged["review_amended"]) == "TENDER_REVISION_STALE"
    amended = packaged["commercial_amended"]
    assert amended["live_status"] == "REASSESSMENT_REQUIRED"
    assert any("tender amended" in r for r in amended["reassessment_reasons"])
    assert err(packaged["review_superseded"]) == "STALE_REVIEW"
    assert err(packaged["review_wrong_hash"]) == "ASSESSMENT_HASH_MISMATCH"
    assert err(packaged["review_wrong_tender"]) == "TENDER_REVISION_STALE"


def test_independent_internal_review_and_separation_of_duties(packaged):
    assert err(packaged["check_not_owner"]) == "NOT_CLAUSE_OWNER"
    assert err(packaged["review_self"]) == "SEPARATION_OF_DUTIES"                 # dualc assessed a1
    assert err(packaged["review_operator"]) == "ROLE_REQUIRED"
    r = packaged["review"]
    assert r.status_code == 201, r.text
    rv = r.json()
    assert rv["reviewer"] == "cap" and rv["decision"] == "APPROVED" and rv["approvals_synthetic"] is True
    assert rv["package"]["status"] == "LOCKED" and rv["package"]["n0_decision"] == "PASS"
    assert err(packaged["review_dup"]) == "DUPLICATE_REVIEW"


def test_bid_package_export_is_sha256_linked_and_version_locked(packaged):
    bp, a1, t1 = packaged["bp1"], packaged["a1"], packaged["t1"]
    assert bp["status"] == "LOCKED" and bp["live_status"] == "LOCKED" and bp["version"] == 1
    assert bp["artifact"] == f"N6P-{PID}@A" and bp["integrity"]["verified"] is True
    assert bp["binding"] is False and bp["external_submission"] == "NOT_PERFORMED" and bp["data_origin"] == "SYNTHETIC"
    assert any(lbl.startswith("NONBINDING COMMERCIAL PROPOSAL") for lbl in bp["labels"])
    man = bp["manifest"]
    assert bp["manifest_sha256"] == sha256_hex(canonical_json(man)) == bp["integrity"]["n0_payload_sha256"]
    assert (man["assessment_sha256"], man["tender_revision_sha256"]) == (a1["assessment_sha256"], t1["revision_sha256"])
    assert man["approved_by"] == "cap" and man["prepared_by"] == ["co", "dualc"]
    assert (man["mandatory_clauses"], man["mandatory_verified"], man["documents_prepared"]) == (2, 2, 3)
    names = {e["name"].split(":")[0] for e in man["entries"]}
    assert {"tender_revision", "tender_source_document", "amendment", "assessment", "terms", "cost_basis",
            "compliance_matrix", "approval", "technical_ref", "document", "sensitivity_run"} <= names
    entries = {e["name"]: e["sha256"] for e in man["entries"]}
    assert entries[f"assessment:{a1['assessment_id']}"] == a1["assessment_sha256"]
    assert entries["document:DOC-EMD"] == fsha("DOC-EMD")
    assert entries[f"sensitivity_run:{packaged['sens']['run_id']}"] == packaged["sens"]["run_sha256"]
    assert {r["scope"] for r in bp["approval_records"]} == {"EVIDENCE_ATTESTATION", "RELEASE"}
    assert bp["financial_assumptions"]["funding"] == "SIMULATED (N7)"
    refs = {x["ref"].split("@")[0]: x["artifact_type"] for x in bp["technical_references"]}
    assert refs["MB-B-1"] == "MARKET_BATCH" and "PRD" in refs.values() and "BOM_RELEASE" in refs.values()
    n0 = packaged["n0_proposal"]
    assert n0["decision"]["decision"] == "PASS" and n0["decision"]["allowed_destinations"] == []
    assert n0["canonical_artifact"]["synthetic"] is True and n0["canonical_artifact"]["artifact_type"] == \
        "COMMERCIAL_PROPOSAL"
    stale = packaged["bp_stale"]
    assert stale["live_status"] == "STALE" and stale["version"] == 1
    assert any("tender amended" in r or "newer" in r for r in stale["stale_reasons"])
    bp2 = packaged["bp2"]
    assert packaged["review_v2"].status_code == 201, packaged["review_v2"].text
    assert bp2["version"] == 2 and bp2["artifact"] == f"N6P-{PID}@B" and bp2["live_status"] == "LOCKED"
    assert bp2["manifest"]["tender_revision"] == 3 and bp2["manifest_sha256"] != bp["manifest_sha256"]


def test_tender_tables_are_append_only(env, packaged):
    eng = create_engine(str(env.c.app.state.settings.database_url))
    with eng.connect() as conn:
        for table in N6_TENDER_TABLES:
            assert conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar(), table
            with pytest.raises(DatabaseError, match="append-only"):
                conn.execute(text(f"UPDATE {table} SET tenant_id = 'x'"))
            with pytest.raises(DatabaseError, match="append-only"):
                conn.execute(text(f"DELETE FROM {table}"))
    eng.dispose()


# ==============================================================================================
# authorization, contracts, dashboard, smoke
# ==============================================================================================
def test_demo_keys_separate_preparation_from_review(make_n1):
    demo, appr = "demo-key-" + "x" * 16, "approver-key-" + "y" * 16
    n = make_n1(demo_api_key=demo, approver_key=appr, demo_tenant="demo")
    h = lambda k: {"Authorization": f"Bearer {k}"}                                  # noqa: E731
    terms = {"terms_id": "N6T-K", "project_id": "PRJ-K", "prd_id": "P", "customer_ref": "BUYER-SYN",
             "currency": "INR", "unit_price": "10", "quantity": 1, "payment_terms": "on delivery",
             "receipts": [{"movement_id": "R", "date": "2027-01-01", "amount": "10", "milestone": "ON_DELIVERY"}]}
    review = {"assessment_sha256": "a" * 64, "tender_revision_sha256": "b" * 64, "decision": "APPROVED",
              "reason": "synthetic review"}
    assert n.c.post("/v1/n6/terms", headers=h(appr), json=terms).status_code == 403
    assert n.c.post("/v1/n6/terms", headers=h(demo), json=terms).status_code == 201
    r = n.c.post("/v1/n6/projects/PRJ-K/review", headers=h(demo), json=review)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "ROLE_REQUIRED"
    assert n.c.post("/v1/n6/projects/PRJ-K/review", headers=h(appr), json=review).status_code == 409
    assert n.c.get("/v1/n6/projects/PRJ-K/compliance-matrix", headers=h(appr)).status_code == 404


def test_twelve_n6_paths_and_v2_schemas():
    spec = json.loads((ROOT / "schemas" / "openapi_combined_n0_n8_n6v2.json").read_text())
    paths = sorted(p for p in spec["paths"] if p.startswith("/v1/n6/"))
    assert len(paths) == 12, paths
    assert sum(1 for p in paths for m in spec["paths"][p] if m in ("get", "post")) == 14
    for new in ("/v1/n6/projects/{pid}/compliance-matrix", "/v1/n6/projects/{pid}/pricing-sensitivity",
                "/v1/n6/projects/{pid}/bid-package"):
        assert new in paths, new
    files = {p.name for p in (ROOT / "schemas" / "n6").glob("*.schema.json")}
    assert files == {f"{n}.schema.json" for n in N6_V2_SCHEMAS}
    for name in ("AmendmentEntry", "PriceSensitivityRequest", "PriceSensitivityScenario", "TenderClause",
                 "RequiredDocument", "TenderIntake"):
        doc = json.loads((ROOT / "schemas" / "n6" / f"{name}.schema.json").read_text())
        assert doc["title"] == name and doc["$schema"].endswith("2020-12/schema")
    intake = json.loads((ROOT / "schemas" / "n6" / "TenderIntake.schema.json").read_text())
    assert intake["properties"]["data_origin"]["const"] == "SYNTHETIC"
    assert intake["$defs"]["TenderSource"]["properties"]["portal_connection"]["const"] == "NONE"


def test_dashboard_has_n6_v2_controls(env):
    html = env.c.get("/mvp", None).text
    for el in ("n6-load", "n6-matrix", "n6-claim", "n6-check", "n6-assess", "n6-sensitivity", "n6-scenarios",
               "n6-review", "n6-bid-package", "n6-export"):
        assert f'id="{el}"' in html, el
    assert "SYNTHETIC" in html and "No GeM / CPPP" in html and "innerHTML" not in html


def test_smoke_n6_v2_and_smoke_n8_both_run(tmp_path, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location("smoke_n6_v2", str(ROOT / "scripts" / "smoke_n6_v2.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = mod.main(["--workdir", str(tmp_path), "--with-n8"])
    assert (out["project_cost"], out["sales_value"], out["contribution_margin_pct"]) == ("4750.00", "10000", "52.5000")
    assert (out["security_exposure"], out["cash_headroom"]) == ("700.00", "2250.00")
    assert (out["mandatory_verified"], out["mandatory"], out["documents_prepared"]) == (2, 2, 3)
    assert out["bid_recommendation"] == "BID_CANDIDATE_FOR_INTERNAL_REVIEW" and len(out["scenarios"]) == 3
    assert {k: v["margin"] for k, v in out["scenarios"].items()} == {
        "S1-DISCOUNT-10": "47.2222", "S2-COST-15": "45.3750", "S3-SECURITY-10PP": "52.5000"}
    assert out["base_unchanged"] is True and out["review"] == "APPROVED" and out["package_status"] == "LOCKED"
    assert out["integrity_verified"] is True and out["binding"] is False
    assert out["external_submission"] == "NOT_PERFORMED" and out["data_origin"] == "SYNTHETIC"
    assert out["n8_compatibility"]["state"] == "READY_FOR_LIFECYCLE_REVIEW"
    assert out["n8_compatibility"]["affected_units"] == 1 and len(out["n8_compatibility"]["released_to"]) == 5
    printed = capsys.readouterr().out
    assert "NONBINDING COMMERCIAL PROPOSAL" in printed and "portal_connection NONE" in printed
