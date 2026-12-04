"""N6 v2 smoke run on SYNTHETIC data only (temp database and object store, no network, no portal, no bank).

    python scripts/smoke_n6_v2.py [--workdir DIR] [--json] [--with-n8]

Chain: N0 → N2 → N3 → N5 (the synthetic two-component BOM, ₹244 material for 10 units) → N6 customer terms
(10 × ₹1,000 = ₹10,000 sales value) → N7 analyze / independent review → N0 FINANCE_DOSSIER (adjusted project
cost ₹4,750.00, released to N6 only) → N6 v2 tender execution:

    N6.1  synthetic tender TND-SYN-24V (no GeM / CPPP connection) + amendment 1 (deadline extension)
    N6.2  2 mandatory clauses (eligibility declaration; 24 V output against the N2 PRD requirement) and
          1 preferred clause; claims by demo-operator, both mandatory items verified by their owner
          (demo-approver)
    N6.3  3 required documents prepared (synthetic file hashes); bid and internal deadlines
    N6.4  margin 52.5000 % vs N7 policy; performance security 5 % + EMD ₹200 = ₹700 vs SIMULATED headroom
    N6.5  BID_CANDIDATE_FOR_INTERNAL_REVIEW; 3 pricing scenarios (10 % discount, 15 % cost increase,
          +10 pp security) that never change the quotation
    N6.6  independent internal review with N0_APPROVER_KEY → N0 COMMERCIAL_PROPOSAL (routed to no node)
          → SHA-256-linked, version-locked, NONBINDING bid-package manifest

Tender preparation runs with ``N0_DEMO_API_KEY`` (demo-operator); clause verification and the review run
with the separate ``N0_APPROVER_KEY`` (demo-approver). Every tender, eligibility declaration, evidence item
and approval is SYNTHETIC: official eligibility is never verified, nothing is submitted, signed,
purchased or banked.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import secrets
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.n1.config import N1Settings  # noqa: E402
from app.n3.config import N3Settings  # noqa: E402
from app.n4.config import N4Settings  # noqa: E402
from app.n5.config import N5Settings  # noqa: E402
from app.n7.config import N7Settings  # noqa: E402
from app.n8.config import N8Settings  # noqa: E402

SYNTHETIC = ("SYNTHETIC TENDER: fabricated tender, declarations, evidence and approvals; no portal connection, "
             "no official eligibility verification, no submission, contract, purchase or banking.")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _file_sha(label: str) -> str:
    return hashlib.sha256(f"SYNTHETIC tender document: {label}".encode()).hexdigest()


def finance_case(s7, prd_id: str, pk: dict, terms_version: int) -> dict:
    """N7 case whose adjusted project cost is exactly ₹4,750.00 (contingency 0)."""
    return {
        "case_ref": "SMOKE-N6V2", "prd_id": prd_id,
        "sourcing_handoff": {"artifact_id": pk["N7"]["artifact_id"], "revision": pk["N7"]["revision"]},
        "n6_terms": {"terms_id": "N6T-TENDER", "version": terms_version}, "release_source_id": "SRC-FIN",
        "development_costs": [s7._cost("NRE-DESIGN", "NRE_DESIGN", "1500", "N3"),
                              s7._cost("VAL-TEST", "VALIDATION_TESTING", "500", "N4")],
        "manufacturing_costs": [s7._mfg("EMS", "EMS_ASSEMBLY", "PER_UNIT", "100", 10),
                                s7._mfg("TEST", "TESTING", "PER_UNIT", "30", 10),
                                s7._mfg("FREIGHT", "FREIGHT", "LOT", "200", 1)],
        "allowances": [s7._cost("WARRANTY", "WARRANTY_ALLOWANCE", "300"),
                       s7._cost("FINANCING", "FINANCING_ALLOWANCE", "200")],
        "additional_costs": [s7._cost("PM", "PROGRAM_MANAGEMENT", "506")],
        "contingency_rate": "0", "target_margin": "0.25",
        "supplier_payments": [s7._pay("P-MAT", "MATERIAL", "244.00", "2027-01-15"),
                              s7._pay("P-NRE", "NRE-DESIGN", "1500", "2027-01-20"),
                              s7._pay("P-PM", "PM", "506", "2027-02-01"),
                              s7._pay("P-VAL", "VAL-TEST", "500", "2027-02-10"),
                              s7._pay("P-EMS", "EMS", "1000", "2027-02-25"),
                              s7._pay("P-TEST", "TEST", "300", "2027-02-25"),
                              s7._pay("P-FRT", "FREIGHT", "200", "2027-03-05"),
                              s7._pay("P-WAR", "WARRANTY", "300", "2027-03-20"),
                              s7._pay("P-FIN", "FINANCING", "200", "2027-03-31")],
        "funding": {"opening_cash": "4000", "minimum_cash_buffer": "500", "as_of": "2027-01-01", "currency": "INR",
                    "basis": "SIMULATED", "bank_verified": False, "note": "SIMULATED planning balance"},
        "stress": {"material_escalation_pct": "10", "non_material_escalation_pct": "5", "customer_delay_days": 30,
                   "added_costs": [{"cost_id": "S-EXPEDITE", "amount": "120", "date": "2027-03-01",
                                    "description": "expedite freight (illustrative)"}]},
        "synthetic": True}


def tender_body(pid: str, prd_ref: str, req_id: str, due: datetime) -> dict:
    return {
        "tender_id": "TND-SYN-24V", "title": "SYNTHETIC: supply of 10 × 24 V industrial power supplies",
        "buyer_ref": "BUYER-SYN-01", "data_origin": "SYNTHETIC",
        "source": {"source_id": "SRC-TENDER-SYN", "document_sha256": _file_sha("tender notice v0"),
                   "portal_reference": "SYNTHETIC/NO-PORTAL/0001", "portal_connection": "NONE"},
        "terms_id": "N6T-TENDER", "quantity": 10, "currency": "INR", "bid_due_at": _iso(due), "prep_buffer_days": 3,
        "performance_security_pct": "5", "emd_amount": "200",
        "clauses": [
            {"clause_id": "CL-ELIG-01", "category": "ELIGIBILITY", "requirement": "MANDATORY",
             "text": "Bidder declares MSE status and no debarment (synthetic declaration)",
             "reviewer_owner": "demo-approver", "evidence_required": ["DOC-EMD"]},
            {"clause_id": "CL-TECH-01", "category": "TECHNICAL", "requirement": "MANDATORY",
             "text": "Output voltage 24 V within the PRD tolerance", "reviewer_owner": "demo-approver",
             "evidence_required": ["DOC-TCS"], "upstream_ref": f"{prd_ref}#{req_id}"},
            {"clause_id": "CL-DEL-01", "category": "DELIVERY", "requirement": "PREFERRED",
             "text": "Delivery within 60 days of order", "reviewer_owner": "demo-approver"}],
        "required_documents": [
            {"doc_id": "DOC-TCS", "title": "Technical compliance sheet", "kind": "TECHNICAL_COMPLIANCE_SHEET",
             "linked_clauses": ["CL-TECH-01"]},
            {"doc_id": "DOC-PRICE", "title": "Price schedule (internal draft)", "kind": "PRICE_SCHEDULE"},
            {"doc_id": "DOC-EMD", "title": "EMD declaration (synthetic)", "kind": "EMD_DECLARATION",
             "linked_clauses": ["CL-ELIG-01"]}]}


SCENARIOS = [
    {"scenario_id": "S1-DISCOUNT-10", "label": "10 % price discount", "price_discount_pct": "10"},
    {"scenario_id": "S2-COST-15", "label": "15 % cost increase", "cost_increase_pct": "15"},
    {"scenario_id": "S3-SECURITY-10PP", "label": "+10 pp performance security", "additional_security_pct": "10"}]


def chain_to_tender(s7, n5, n3, d, call, demo: dict, appr: dict) -> dict:
    rupees = s7.rupees
    print("ATHENA N6 v2 smoke: " + SYNTHETIC + "\n")
    prd_req = n5.design_to_n5(n3, d)
    pid, prd_id = prd_req["project_id"], prd_req["prd_id"]
    pk = s7._n5_handoff(n5, d, prd_req)
    for sid, uses, why in (("SRC-FIN", ["COMMERCIAL", "FINANCE"], "synthetic finance drafts, internal use"),
                           ("SRC-TENDER-SYN", ["COMMERCIAL"], "synthetic tender documents, internal use only")):
        d.call("post", "/v1/sources/register", "demo.steward", json={
            "source_id": sid, "tenant_id": "demo", "publisher": f"ATHENA (synthetic) {sid}", "license": "proprietary",
            "permitted_use": uses, "data_origin": "SYNTHETIC"})
        d.call("post", f"/v1/sources/demo/{sid}/approve", "demo.rights", json={"decision": "APPROVED", "reason": why})

    terms = call("post", "/v1/n6/terms", demo, json={
        "terms_id": "N6T-TENDER", "project_id": pid, "prd_id": prd_id, "customer_ref": "BUYER-SYN-01",
        "currency": "INR", "unit_price": "1000", "quantity": 10, "payment_terms": "30% advance, balance on delivery",
        "receipts": [{"movement_id": "R-ADV", "date": "2027-01-10", "amount": "3000", "milestone": "ADVANCE"},
                     {"movement_id": "R-DEL", "date": "2027-03-15", "amount": "7000", "milestone": "ON_DELIVERY"}],
        "synthetic": True})
    print(f"N6  terms {terms['terms_id']} v{terms['version']}: 10 × {rupees(terms['unit_price'])} = sales value "
          f"{rupees(10 * int(terms['unit_price']))} (by demo-operator)")
    a7 = d.call("post", f"/v1/n7/projects/{pid}/analyze", "demo.fan",
                json=finance_case(s7, prd_id, pk, terms["version"])).json()
    c, cash = a7["cost"], a7["cash"]
    print(f"N7  adjusted project cost {rupees(c['revised_cost'])}; SIMULATED cash minimum {rupees(cash['min_balance'])} "
          f"on {cash['min_balance_date']}, buffer {rupees(cash['minimum_cash_buffer'])}; state {a7['state']}")
    rv7 = d.call("post", f"/v1/n7/projects/{pid}/review", "demo.fap", json={
        "assessment_sha256": a7["assessment_sha256"], "decision": "APPROVED",
        "reason": "synthetic figures recomputed; simulated funding acknowledged"}).json()
    dos = rv7["dossier"]
    print(f"N7  reviewed dossier {dos['artifact_id']}@{dos['revision']} N0 {dos['n0_decision']} → {dos['status']}")

    handoff = d.call("get", f"/v1/artifacts/{pk['N6']['artifact_id']}", "demo.auditor").json()["canonical_artifact"]
    bom_ref = handoff["payload"]["bom_ref"]
    bom = d.call("get", f"/v1/artifacts/{bom_ref.split('@')[0]}", "demo.auditor").json()["canonical_artifact"]
    prd_ref = bom["payload"]["prd_ref"]
    prd = d.call("get", f"/v1/artifacts/{prd_ref.split('@')[0]}", "demo.auditor").json()["canonical_artifact"]
    req_id = next(r["req_id"] for r in prd["payload"]["requirements"] if r["parameter"] == "output_voltage_v")

    now = datetime.now(timezone.utc).replace(microsecond=0)
    t0 = call("post", f"/v1/n6/projects/{pid}/tender", demo, json=tender_body(pid, prd_ref, req_id,
                                                                              now + timedelta(days=21)))
    print(f"N6.1 tender {t0['tender_id']} r{t0['revision']} ({t0['revision_sha256'][:12]}…): "
          f"{len(t0['intake']['clauses'])} clauses, {len(t0['intake']['required_documents'])} required documents, "
          f"source {t0['intake']['source']['source_id']} (SYNTHETIC, portal_connection NONE)")
    t1 = call("post", f"/v1/n6/projects/{pid}/tender/amendments", demo, json={
        "amendment_no": 1, "base_revision_sha256": t0["revision_sha256"], "issued_at": _iso(now),
        "summary": "Corrigendum 1: bid due date extended by 7 days", "source_document_sha256": _file_sha("corr-1"),
        "changes": [{"op": "EXTEND_DEADLINE", "bid_due_at": _iso(now + timedelta(days=28))}]})
    print(f"     amendment 1 against r0 → r{t1['revision']} ({t1['revision_sha256'][:12]}…), due "
          f"{t1['intake']['bid_due_at']}")

    ev = call("post", f"/v1/n6/projects/{pid}/compliance-matrix", demo, json={
        "tender_revision_sha256": t1["revision_sha256"],
        "claims": [{"clause_id": "CL-ELIG-01", "position": "COMPLIES", "evidence_refs": ["DOC:DOC-EMD"],
                    "declaration": "SYNTHETIC declaration: registered MSE, not debarred (fabricated for the demo)"},
                   {"clause_id": "CL-TECH-01", "position": "COMPLIES", "evidence_refs": [bom_ref, "DOC:DOC-TCS"]},
                   {"clause_id": "CL-DEL-01", "position": "COMPLIES", "evidence_refs": ["DOC:DOC-PRICE"]}],
        "documents": [{"doc_id": x, "status": "PREPARED", "file_sha256": _file_sha(x)}
                      for x in ("DOC-TCS", "DOC-PRICE", "DOC-EMD")]})
    print(f"N6.2 claims by demo-operator: {ev['summary']['mandatory_verified']}/{ev['summary']['mandatory']} "
          f"mandatory verified, {ev['summary']['outstanding_issues']} outstanding issue(s)")
    m = call("post", f"/v1/n6/projects/{pid}/compliance-matrix", appr, json={
        "tender_revision_sha256": t1["revision_sha256"],
        "checks": [{"clause_id": "CL-ELIG-01", "verified": True, "note": "synthetic declaration present"},
                   {"clause_id": "CL-TECH-01", "verified": True, "note": "BOM PASS artifact matches PRD R-ref"}]})
    s = m["summary"]
    print(f"     owner checks by demo-approver: {s['mandatory_verified']}/{s['mandatory']} mandatory verified, "
          f"preferred {s['preferred_met']}/{s['preferred']}")
    print(f"N6.3 documents prepared {s['documents_prepared']}/{s['required_documents']}; outstanding issues "
          f"{s['outstanding_issues']}; matrix {m['matrix_sha256'][:12]}…")

    a = call("post", f"/v1/n6/projects/{pid}/assess", demo, json={"terms_id": "N6T-TENDER",
                                                                  "reason": "tender bid / no-bid screen"})
    risk = a["tender"]["commercial_risk"]
    print(f"N6.4 cost basis {a['cost_basis']}: project cost {rupees(risk['project_cost'])}, sales "
          f"{rupees(risk['revenue'])} → margin {risk['contribution_margin_pct']} % (N7 policy ≥ "
          f"{risk['min_margin_policy_pct']} %), floor {rupees(risk['p_min_unit'])}/unit")
    print(f"     security {risk['performance_security_pct']} % + EMD {rupees(risk['emd_amount'])} = "
          f"{rupees(risk['security_exposure'])} vs SIMULATED headroom {rupees(risk['cash_headroom'])} "
          f"(within: {risk['exposure_within_headroom']})")
    print(f"N6.5 recommendation {a['bid_recommendation']} (assessment {a['assessment_sha256'][:16]}…)")

    sens = call("post", f"/v1/n6/projects/{pid}/pricing-sensitivity", demo,
                json={"assessment_sha256": a["assessment_sha256"], "scenarios": SCENARIOS})
    for sc in sens["scenarios"]:
        print(f"     {sc['scenario_id']:<18} margin {sc['contribution_margin_pct']} % (Δ {sc['margin_delta_pct']}), "
              f"exposure {rupees(sc['security_exposure'])} → {sc['screen']}")
    print(f"     base quotation unchanged: {sens['base_unchanged']}")

    rv = call("post", f"/v1/n6/projects/{pid}/review", appr, json={
        "assessment_sha256": a["assessment_sha256"], "tender_revision_sha256": t1["revision_sha256"],
        "decision": "APPROVED", "reason": "matrix, documents and arithmetic checked; synthetic, internal only"})
    pkg = rv["package"]
    print(f"N6.6 independent review by demo-approver → {pkg['artifact']} N0 {pkg['n0_decision']} → {pkg['status']}")
    bp = call("get", f"/v1/n6/projects/{pid}/bid-package", demo)
    print(f"     bid package v{bp['version']} {bp['live_status']}: {len(bp['manifest']['entries'])} SHA-256 entries, "
          f"integrity verified {bp['integrity']['verified']}, binding {bp['binding']}, external submission "
          f"{bp['external_submission']}")
    print(f"\n{bp['manifest']['proposal_scope']}\n{bp['manifest']['data_label']}")
    return {"project_id": pid, "project_cost": risk["project_cost"], "sales_value": risk["revenue"],
            "contribution_margin_pct": risk["contribution_margin_pct"], "security_exposure": risk["security_exposure"],
            "cash_headroom": risk["cash_headroom"], "tender_revision": t1["revision"],
            "mandatory_verified": s["mandatory_verified"], "mandatory": s["mandatory"],
            "documents_prepared": s["documents_prepared"], "bid_recommendation": a["bid_recommendation"],
            "scenarios": {sc["scenario_id"]: {"margin": sc["contribution_margin_pct"], "screen": sc["screen"]}
                          for sc in sens["scenarios"]},
            "base_unchanged": sens["base_unchanged"], "review": rv["decision"], "package_status": bp["live_status"],
            "package_artifact": bp["artifact"], "manifest_sha256": bp["manifest_sha256"],
            "manifest_entries": len(bp["manifest"]["entries"]), "integrity_verified": bp["integrity"]["verified"],
            "binding": bp["binding"], "external_submission": bp["external_submission"],
            "data_origin": bp["data_origin"]}


def run(workdir: Path) -> dict:
    s7 = _load("smoke_n7")
    n5 = s7._n5_demo()
    n3 = n5._n3_demo()
    n3.USERS.update(s7.N7_USERS)
    kicad, ngspice, _ = n3._tools()
    demo_key, approver_key = "demo-" + secrets.token_urlsafe(24), "approver-" + secrets.token_urlsafe(24)
    app = create_app(Settings(database_url=f"sqlite:///{workdir}/smoke.db", storage_root=f"{workdir}/objects",
                              tokens={}, jwt_secret=n3.SECRET, jwt_issuer="athena-demo"),
                     n1_settings=N1Settings(),
                     n3_settings=N3Settings(kicad_cli=kicad, ngspice=ngspice, jobs_inline=True, workroot=f"{workdir}/jobs"),
                     n4_settings=N4Settings(), n5_settings=N5Settings(), n7_settings=N7Settings(),
                     n8_settings=N8Settings(), demo_api_key=demo_key, approver_key=approver_key, demo_tenant="demo")
    try:
        client = TestClient(app)
        d = n3.Demo(client)

        def call(method: str, path: str, headers: dict, ok=(200, 201), **kw):
            r = getattr(client, method)(path, headers=headers, **kw)
            if ok and r.status_code not in ok:
                raise SystemExit(f"{method.upper()} {path} → {r.status_code}: {r.text[:800]}")
            return r.json()

        return chain_to_tender(s7, n5, n3, d, call, {"Authorization": f"Bearer {demo_key}"},
                               {"Authorization": f"Bearer {approver_key}"})
    finally:
        app.state.n3.worker.shutdown()


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workdir", type=Path, default=None)
    ap.add_argument("--json", action="store_true", help="also print the summary as JSON")
    ap.add_argument("--with-n8", action="store_true", help="then run scripts/smoke_n8.py on the same build")
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        base = args.workdir or Path(tmp)
        base.mkdir(parents=True, exist_ok=True)
        (base / "n6v2").mkdir(exist_ok=True)
        out = run(base / "n6v2")
        if args.with_n8:
            (base / "n8").mkdir(exist_ok=True)
            n8 = _load("smoke_n8").run(base / "n8")
            out["n8_compatibility"] = {"state": n8["state"], "affected_units": n8["affected_units"],
                                       "released_to": n8["released_to"]}
    if args.json:
        print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":  # pragma: no cover
    main()
