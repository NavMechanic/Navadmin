"""N7 HTTP API under /v1/n7: the eight finance endpoints, roles, tenant isolation, request validation and
feedback that never alters an assessment."""
from __future__ import annotations

from n7_support import FIN_ART, PID, blocking


def test_health_is_public_and_declares_no_integrations(ready7):
    r = ready7.c.get("/v1/n7/health", None)
    assert r.status_code == 200
    h = r.json()
    assert h["status"] == "ok" and h["node"] == "N7" and h["version"] == "1.0.0"
    assert h["integrations"] == {"bank": None, "erp": None, "tax_gst": None, "lender_covenants": None}
    assert h["models_at_runtime"] == [] and "SIMULATED" in h["funding"]


def test_analyze_assessment_preview_report(ready7):
    f = ready7
    a = f.analyze(f.case("API-1"))
    assert a["state"] == "INTERNAL_FINANCE_DRAFT_READY", blocking(a)
    assert len(a["assessment_sha256"]) == 64 and a["engine_version"] == "n7-engine/1.0.0"
    assert a["pinned"]["sourcing_ref"].startswith("PRC-PSU-120W-N7@") and a["pinned"]["n6_terms_ref"] == "N6T-PSU@1"
    assert "SIMULATED FUNDING" in a["funding_label"] and "NONBINDING" in a["nonbinding_scope"]
    got = f.c.get(f"/v1/n7/projects/{PID}/assessment", "aud").json()
    assert got["assessment"]["assessment_sha256"] == a["assessment_sha256"] and got["live_status"] == "CURRENT"
    assert got["review"] is None
    pv = f.c.get(f"/v1/n7/projects/{PID}/preview", "fap").json()
    assert pv["preview"] is True and pv["released"] is False and pv["reviewable"] is True
    assert pv["artifact_id"] == FIN_ART and pv["payload"]["approved_by"] is None
    assert pv["payload"]["cash"]["bank_verified"] is False and pv["payload"]["binding"] is False
    assert pv["requires"] == {"role": "finance_approver", "assessment_sha256": a["assessment_sha256"],
                              "not_one_of": ["co", "fan"]}
    rep = f.c.get(f"/v1/n7/projects/{PID}/report", "co").json()
    assert rep["schema_version"] == "N7FinancialDossierReport.v1" and rep["assessment"]["assessment_id"] == \
        a["assessment_id"]
    assert rep["handoff"]["status"] == "NONE" and rep["audit_trail"]
    h = f.c.get(f"/v1/n7/projects/{PID}/handoff", "aud").json()
    assert h["status"] == "NONE" and h["current"] is None and h["binding"] is False


def test_unknown_project_is_404(ready7):
    for ep in ("assessment", "preview", "report"):
        r = ready7.c.get(f"/v1/n7/projects/PRJ-NONE/{ep}", "aud")
        assert r.status_code == 404 and r.json()["detail"]["code"] == "NO_ASSESSMENT"


def test_roles_are_enforced(ready7):
    f = ready7
    for who in ("fo", "co", "fap", "pan"):
        r = f.c.post(f"/v1/n7/projects/{PID}/analyze", who, json=f.case(f"ROLE-{who}"))
        assert r.status_code == 403 and r.json()["detail"]["code"] == "ROLE_REQUIRED", who
    sha = f.c.get(f"/v1/n7/projects/{PID}/assessment", "aud").json()["assessment"]["assessment_sha256"]
    for who in ("fan", "co", "pap"):
        r = f.fin_review(sha, who=who)
        assert r.status_code == 403 and r.json()["detail"]["code"] == "ROLE_REQUIRED", who
    assert f.c.get(f"/v1/n7/projects/{PID}/report", "ana").status_code == 403


def test_authentication_required(ready7):
    assert ready7.c.post(f"/v1/n7/projects/{PID}/analyze", None, json=ready7.case("NOAUTH")).status_code == 401
    assert ready7.c.get(f"/v1/n7/projects/{PID}/report", None).status_code == 401


def test_tenant_isolation(ready7):
    f = ready7
    assert f.c.get(f"/v1/n7/projects/{PID}/assessment", "gfan").status_code == 404
    r = f.c.post(f"/v1/n7/projects/{PID}/analyze", "gfan", json=f.case("GLOBEX-1"))
    assert r.status_code == 404                     # acme's N6 terms do not exist in globex


def test_request_validation(ready7):
    f = ready7
    body = f.case("VAL-1")
    body["unexpected"] = 1
    assert f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body).status_code == 422
    body = f.case("VAL-2", contingency_rate="0.9")
    assert f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body).status_code == 422
    body = f.case("VAL-3", supplier_payments=[])
    assert f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body).status_code == 422
    body = f.case("VAL-4")
    body["development_costs"][0]["evidence"] = []
    assert f.c.post(f"/v1/n7/projects/{PID}/analyze", "fan", json=body).status_code == 422
    assert f.fin_review("not-a-hash").status_code == 422


def test_feedback_is_recorded_and_never_alters_the_assessment(ready7):
    f = ready7
    a = f.analyze(f.case("FB-1", contingency_rate="0.04"))
    body = {"assessment_sha256": a["assessment_sha256"], "kind": "CORRECTION", "field": "cost.contingency",
            "original_value": a["cost"]["contingency"], "corrected_value": "140.00",
            "reason": "contingency policy is 4.5 % for prototypes"}
    r = f.c.post(f"/v1/n7/projects/{PID}/feedback", "fap", json=body)
    assert r.status_code == 201 and r.json()["applied"] is False and r.json()["assessment_id"] == a["assessment_id"]
    after = f.c.get(f"/v1/n7/projects/{PID}/assessment", "aud").json()["assessment"]
    assert after["assessment_sha256"] == a["assessment_sha256"] and after["cost"]["contingency"] == \
        a["cost"]["contingency"]
    rep = f.c.get(f"/v1/n7/projects/{PID}/report", "aud").json()
    assert any(x["feedback_id"] == r.json()["feedback_id"] for x in rep["feedback"])
    assert any(e["status"] == "FEEDBACK_CORRECTION" for e in rep["audit_trail"])
    bad = f.c.post(f"/v1/n7/projects/{PID}/feedback", "fan", json={**body, "assessment_sha256": "f" * 64})
    assert bad.status_code == 404
    assert f.c.post(f"/v1/n7/projects/{PID}/feedback", "co", json=body).status_code == 403


def test_legacy_intake_still_works(ready7):
    f = ready7
    r = f.c.post("/v1/n7/intake", "fo", json={"artifact_id": "PRC-PSU-120W-N7", "revision": f.n7_revision()})
    assert r.status_code in (201, 409), r.text
