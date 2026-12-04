"""N7.6 independent review: the exact assessment hash plus a separate signed finance_approver identity
(not the analyst, case submitter or N6 terms author), BLOCK / REWORK never approvable, one review per
assessment, the attestation on N0's approval chain and the N0-recomputed, N6-only dossier release."""
from __future__ import annotations

from app.repository import Repository
from n7_support import FIN_ART, PID


def _code(r):
    return r.json()["detail"]["code"]


def test_approval_releases_an_n0_checked_dossier_to_n6_only(flow7):
    f = flow7
    f.finance_ready()
    a, rv = f.approved()
    d = rv["dossier"]
    assert rv["reviewer"] == "fap" and rv["assessment_sha256"] == a["assessment_sha256"]
    assert d["status"] == "RELEASED" and d["n0_decision"] == "PASS" and d["violated_codes"] == []
    p = d["payload"]
    assert p["approved_by"] == "fap" and p["prepared_by"] == ["co", "fan"] and p["target"] == "N6"
    assert p["assessment_sha256"] == a["assessment_sha256"] and p["binding"] is False
    art = f.c.get(f"/v1/artifacts/{FIN_ART}", "aud").json()
    assert art["canonical_artifact"]["release_stage"] == "PROTOTYPE"
    assert sorted(art["canonical_artifact"]["source_artifact_ids"]) == sorted(
        [p["sourcing_ref"], p["bom_ref"], p["prd_ref"]])
    rel = art["releases"][-1]
    assert rel["status"] == "RELEASED" and rel["target_nodes"] == ["N6"]
    with f.c.app.state.db.session() as s:
        ev = Repository(s).approvals_for("acme", f"n7-assessment:{a['assessment_id']}")
        rel_ap = Repository(s).approvals_for("acme", FIN_ART, scope="RELEASE")
    assert [(x.scope, x.approver_role, x.approver_id, x.exact_revision) for x in ev] == [
        ("EVIDENCE_ATTESTATION", "finance_approver", "fap", a["assessment_sha256"][:32])]
    assert [x.approver_id for x in rel_ap] == ["fap"]
    verify = f.c.get("/v1/audit/verify", "aud").json()
    assert verify["audit"]["ok"] and verify["approvals"]["ok"]


def test_separation_of_duties(flow7):
    f = flow7
    f.finance_ready()
    a = f.analyze(f.case("SOD-1"), who="dualf")
    r = f.fin_review(a["assessment_sha256"], who="dualf")
    assert r.status_code == 403 and _code(r) == "SEPARATION_OF_DUTIES"
    # the N6 terms author may not approve the finance case priced on those terms
    f.terms(terms_id="N6T-COFA", who="cofa")
    b = f.analyze(f.case("SOD-2", n6_terms={"terms_id": "N6T-COFA", "version": 1}))
    r = f.fin_review(b["assessment_sha256"], who="cofa")
    assert r.status_code == 403 and _code(r) == "SEPARATION_OF_DUTIES"
    assert f.fin_review(b["assessment_sha256"], who="fap").status_code == 201


def test_review_requires_the_exact_current_hash(flow7):
    f = flow7
    f.finance_ready()
    f.analyze(f.case("HASH-1"))
    r = f.fin_review("0" * 64)
    assert r.status_code == 409 and _code(r) == "ASSESSMENT_HASH_MISMATCH"


def test_block_and_rework_are_never_approvable_but_can_be_rejected(flow7):
    f = flow7
    f.finance_ready()
    body = f.case("BLK-1")
    body["funding"]["opening_cash"] = "100"
    blk = f.analyze(body)
    assert blk["state"] == "BLOCK"
    r = f.fin_review(blk["assessment_sha256"])
    assert r.status_code == 409 and _code(r) == "BLOCK_NOT_APPROVABLE"
    rej = f.fin_review(blk["assessment_sha256"], decision="REJECTED", reason="buffer breach confirmed")
    assert rej.status_code == 201 and rej.json()["dossier"] is None
    body = f.case("RWK-1")
    body["stress"]["added_costs"][0]["amount"] = "300"
    rwk = f.analyze(body)
    assert rwk["state"] == "REWORK"
    r = f.fin_review(rwk["assessment_sha256"])
    assert r.status_code == 409 and _code(r) == "REWORK_OPEN"
    assert f.c.get(f"/v1/n7/projects/{PID}/handoff", "aud").json()["status"] == "NONE"


def test_duplicate_review_is_rejected(flow7):
    f = flow7
    f.finance_ready()
    a, _ = f.approved()
    r = f.fin_review(a["assessment_sha256"], who="fap2")
    assert r.status_code == 409 and _code(r) == "DUPLICATE_REVIEW"
    pv = f.c.get(f"/v1/n7/projects/{PID}/preview", "aud").json()
    assert pv["reviewable"] is False and any("already been reviewed" in b for b in pv["blockers"])


def test_rejection_releases_nothing(flow7):
    f = flow7
    f.finance_ready()
    a = f.analyze(f.case("REJ-1"))
    r = f.fin_review(a["assessment_sha256"], decision="REJECTED", reason="NRE estimate not yet signed off")
    assert r.status_code == 201 and r.json()["decision"] == "REJECTED" and r.json()["dossier"] is None
    assert f.c.get(f"/v1/artifacts/{FIN_ART}", "aud").status_code == 404
    assert f.n6_assess()["cost_basis"] == "N7_REVIEW_PENDING"


def test_synthetic_draft_is_released_at_concept_stage(flow7):
    f = flow7
    f.finance_ready()
    a, rv = f.approved(synthetic=True)
    assert a["synthetic_draft"] is True and "SYNTHETIC_DRAFT" in {x["code"] for x in a["findings"]}
    d = rv["dossier"]
    assert d["status"] == "RELEASED" and d["payload"]["synthetic_draft"] is True
    art = f.c.get(f"/v1/artifacts/{FIN_ART}", "aud").json()["canonical_artifact"]
    assert art["synthetic"] is True and art["release_stage"] == "CONCEPT"
    assert art["payload"]["cash"]["bank_verified"] is False and art["payload"]["cash"]["funding_basis"] == "SIMULATED"
