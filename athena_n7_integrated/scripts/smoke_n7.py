"""N7 smoke run on SYNTHETIC data only (temp database and object store, no network, no bank).

    python scripts/smoke_n7.py [--workdir DIR] [--json]

Chain: N0 → N2 → N3 → N5 (the synthetic two-component BOM, ₹244 material for 10 units, from
``examples/run_n5_demo.py``) → N6 customer terms → N7 analyze → independent finance review → N0
FINANCE_DOSSIER (recomputed, CONCEPT stage because the data is synthetic, released to N6 only) → N6
commercial review on the adjusted project cost.

Every balance is SIMULATED: opening cash and the cash buffer are planning assumptions, never
bank-verified. Nothing here is a quotation, bid, accounting entry, tax / GST figure or commitment.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import tempfile
from decimal import Decimal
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

N7_USERS = {"demo.co": ["commercial_operator"], "demo.fan": ["finance_analyst"], "demo.fap": ["finance_approver"]}


def _n5_demo():
    spec = importlib.util.spec_from_file_location("run_n5_demo", ROOT / "examples" / "run_n5_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rupees(v) -> str:
    return f"₹{Decimal(str(v)).quantize(Decimal('0.01'))}"


def _ev(kind="INTERNAL_ESTIMATE", ref="synthetic-estimate-v1", **kw):
    return [{"kind": kind, "ref": ref, **kw}]


def _cost(cid, cat, amount, node="INTERNAL", evidence=None):
    return {"cost_id": cid, "category": cat, "amount": amount, "currency": "INR", "source_node": node,
            "description": f"synthetic {cat.lower().replace('_', ' ')}", "evidence": evidence or _ev()}


def _mfg(cid, cat, basis, unit, qty):
    return {"cost_id": cid, "category": cat, "basis": basis, "unit_amount": unit, "quantity": qty,
            "total": str(Decimal(unit) * qty), "currency": "INR", "source_node": "N5",
            "description": f"synthetic {cat.lower()}", "evidence": _ev("DOCUMENT_SHA256", "synthetic-ems-quote.pdf",
                                                                      sha256="0" * 64)}


def _pay(mid, ref, amount, date):
    return {"movement_id": mid, "direction": "OUT", "date": date, "amount": amount, "currency": "INR", "cost_ref": ref}


def _n5_handoff(n5, d, prd_req) -> dict:
    """N5.1–N5.6 on the synthetic demo data (no rights revocation)."""
    i = d.call("post", "/v1/n5/bom-intakes", "demo.pan", json={
        "prd_id": prd_req["prd_id"], "project_id": prd_req["project_id"], "build_quantity": 10,
        "target_lead_time_days": 30, "release_source_id": "SRC-PRC"}).json()
    for body in json.loads((ROOT / "examples" / "synthetic_n5_supplier.json").read_text()):
        d.call("post", "/v1/n5/suppliers", "demo.pan", json=body)
        d.call("post", f"/v1/n5/suppliers/{body['supplier_id']}/review", "demo.sq", json={
            "decision": "APPROVED", "approved_until": "2030-12-31",
            "verified_channel_manufacturers": [c["manufacturer"] for c in body["channel_proofs"]],
            "attestation": "synthetic supplier: channel proofs checked"})
    for body in json.loads((ROOT / "examples" / "synthetic_n5_quotes.json").read_text()):
        d.call("post", "/v1/n5/quotes", "demo.pan", json={**body, "bom_intake_id": i["intake_id"]})
    r = d.call("post", "/v1/n5/reports", "demo.pan", json={"bom_intake_id": i["intake_id"]}).json()
    d.call("post", "/v1/n5/reviews", "demo.pap", json={
        "report_id": r["report_id"], "report_sha256": r["report_sha256"], "quote_hashes": r["quote_hashes"],
        "decision": "APPROVED", "reason": "synthetic report and quote hashes checked"})
    h = d.call("post", f"/v1/n5/reports/{r['report_id']}/handoffs", "demo.pap", ok=(201, 207),
               json={"targets": ["N6", "N7"]}).json()
    print(f"N5  material baseline {rupees(r['indicative_total'])} for 10 units → "
          + ", ".join(f"{x['target']} {x['artifact_id']}@{x['revision']} {x['status']}" for x in h["packages"]))
    return {x["target"]: x for x in h["packages"]}


def run(workdir: Path) -> dict:
    n5 = _n5_demo()
    n3 = n5._n3_demo()
    n3.USERS.update(N7_USERS)
    kicad, ngspice, _ = n3._tools()
    app = create_app(Settings(database_url=f"sqlite:///{workdir}/smoke.db", storage_root=f"{workdir}/objects",
                              tokens={}, jwt_secret=n3.SECRET, jwt_issuer="athena-demo"),
                     n1_settings=N1Settings(),
                     n3_settings=N3Settings(kicad_cli=kicad, ngspice=ngspice, jobs_inline=True,
                                            workroot=f"{workdir}/jobs"),
                     n4_settings=N4Settings(), n5_settings=N5Settings(), n7_settings=N7Settings())
    try:
        d = n3.Demo(TestClient(app))
        print("ATHENA N7 smoke: SYNTHETIC data, SIMULATED funding (not bank-verified), nonbinding\n")
        prd_req = n5.design_to_n5(n3, d)
        pid, prd_id = prd_req["project_id"], prd_req["prd_id"]
        pk = _n5_handoff(n5, d, prd_req)
        d.call("post", "/v1/sources/register", "demo.steward", json={
            "source_id": "SRC-FIN", "tenant_id": "demo", "publisher": "ATHENA N7 (synthetic)", "license": "proprietary",
            "permitted_use": ["COMMERCIAL", "FINANCE"], "data_origin": "SYNTHETIC"})
        d.call("post", "/v1/sources/demo/SRC-FIN/approve", "demo.rights",
               json={"decision": "APPROVED", "reason": "synthetic finance drafts, internal use"})

        terms = d.call("post", "/v1/n6/terms", "demo.co", json={
            "terms_id": "N6T-DEMO", "project_id": pid, "prd_id": prd_id, "customer_ref": "CUST-SYNTH-01",
            "currency": "INR", "unit_price": "500", "quantity": 10, "payment_terms": "30% advance, balance on delivery",
            "receipts": [{"movement_id": "R-ADV", "date": "2027-01-10", "amount": "1500", "milestone": "ADVANCE"},
                         {"movement_id": "R-DEL", "date": "2027-03-15", "amount": "3500", "milestone": "ON_DELIVERY"}],
            "synthetic": True}).json()
        print(f"N6  terms {terms['terms_id']} v{terms['version']}: 10 × {rupees(terms['unit_price'])}, "
              f"receipts {[r['milestone'] for r in terms['receipts']]}")

        case = {
            "case_ref": "SMOKE-1", "prd_id": prd_id,
            "sourcing_handoff": {"artifact_id": pk["N7"]["artifact_id"], "revision": pk["N7"]["revision"]},
            "n6_terms": {"terms_id": "N6T-DEMO", "version": terms["version"]}, "release_source_id": "SRC-FIN",
            "development_costs": [_cost("NRE-DESIGN", "NRE_DESIGN", "1000", "N3"),
                                  _cost("VAL-TEST", "VALIDATION_TESTING", "500", "N4")],
            "manufacturing_costs": [_mfg("EMS", "EMS_ASSEMBLY", "PER_UNIT", "80", 10),
                                    _mfg("TEST", "TESTING", "PER_UNIT", "20", 10),
                                    _mfg("FREIGHT", "FREIGHT", "LOT", "150", 1)],
            "allowances": [_cost("WARRANTY", "WARRANTY_ALLOWANCE", "100"),
                           _cost("FINANCING", "FINANCING_ALLOWANCE", "60")],
            "additional_costs": [_cost("PM", "PROGRAM_MANAGEMENT", "100")],
            "contingency_rate": "0.05", "target_margin": "0.25",
            "supplier_payments": [_pay("P-MAT", "MATERIAL", "244.00", "2027-01-15"),
                                  _pay("P-NRE", "NRE-DESIGN", "1000", "2027-01-20"),
                                  _pay("P-PM", "PM", "100", "2027-02-01"), _pay("P-VAL", "VAL-TEST", "500", "2027-02-10"),
                                  _pay("P-EMS", "EMS", "800", "2027-02-25"), _pay("P-TEST", "TEST", "200", "2027-02-25"),
                                  _pay("P-FRT", "FREIGHT", "150", "2027-03-05"),
                                  _pay("P-WAR", "WARRANTY", "100", "2027-03-20"),
                                  _pay("P-FIN", "FINANCING", "60", "2027-03-31")],
            "funding": {"opening_cash": "2500", "minimum_cash_buffer": "500", "as_of": "2027-01-01", "currency": "INR",
                        "basis": "SIMULATED", "bank_verified": False, "note": "SIMULATED planning balance"},
            "stress": {"material_escalation_pct": "10", "non_material_escalation_pct": "5", "customer_delay_days": 30,
                       "added_costs": [{"cost_id": "S-EXPEDITE", "amount": "120", "date": "2027-03-01",
                                        "description": "expedite freight (illustrative)"}]},
            "synthetic": True}
        a = d.call("post", f"/v1/n7/projects/{pid}/analyze", "demo.fan", json=case).json()
        c, cash, st = a["cost"], a["cash"], a["stress"]
        print(f"N7.2 baseline {rupees(c['baseline_cost'])} + additional {rupees(c['additional_costs'])} + contingency "
              f"{rupees(c['contingency'])} = revised {rupees(c['revised_cost'])}")
        print(f"     revenue {rupees(c['revenue'])} → contribution margin {c['contribution_margin_pct']} % "
              f"(policy ≥ {c['min_margin_policy_pct']} %); P_min {rupees(c['p_min_unit'])} per unit at "
              f"{Decimal(c['target_margin']) * 100:.0f} % target")
        print(f"N7.3 SIMULATED cash: opening {rupees(cash['opening_cash'])}, buffer {rupees(cash['minimum_cash_buffer'])} "
              f"→ minimum {rupees(cash['min_balance'])} on {cash['min_balance_date']} (bank_verified="
              f"{cash['bank_verified']})")
        print(f"N7.4 illustrative stress minimum {rupees(st['min_balance'])} on {st['min_balance_date']}, breach "
              f"{st['breach']}, stressed margin {st['contribution_margin_pct']} %")
        print(f"N7.5 state {a['state']} (assessment {a['assessment_sha256'][:16]}…)")

        rv = d.call("post", f"/v1/n7/projects/{pid}/review", "demo.fap", json={
            "assessment_sha256": a["assessment_sha256"], "decision": "APPROVED",
            "reason": "synthetic figures recomputed; simulated funding acknowledged"}).json()
        dos = rv["dossier"]
        print(f"N7.6 independent review by demo.fap → {dos['artifact_id']}@{dos['revision']} N0 {dos['n0_decision']} "
              f"→ {dos['status']} to N6 only")
        n6 = d.call("post", f"/v1/n6/projects/{pid}/assess", "demo.co", json={"terms_id": "N6T-DEMO"}).json()
        print(f"N6  cost basis {n6['cost_basis']}: project cost {rupees(n6['project_cost'])}, margin "
              f"{n6['contribution_margin_pct']} %, floor {rupees(n6['p_min_unit'])}/unit → {n6['status']} (nonbinding)")
        summary = {"project_id": pid, "state": a["state"], "assessment_sha256": a["assessment_sha256"],
                   "revised_cost": c["revised_cost"], "contribution_margin_pct": c["contribution_margin_pct"],
                   "min_balance": cash["min_balance"], "stress_min_balance": st["min_balance"],
                   "dossier": {"artifact": f"{dos['artifact_id']}@{dos['revision']}", "status": dos["status"],
                               "n0_decision": dos["n0_decision"]},
                   "n6": {"cost_basis": n6["cost_basis"], "status": n6["status"]},
                   "synthetic": a["synthetic_draft"], "bank_verified": cash["bank_verified"],
                   "funding_basis": cash["funding_basis"], "binding": False}
        print(f"\n{a['funding_label']}\n{a['nonbinding_scope']}")
        return summary
    finally:
        app.state.n3.worker.shutdown()


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workdir", type=Path, default=None)
    ap.add_argument("--json", action="store_true", help="also print the summary as JSON")
    args = ap.parse_args(argv)
    if args.workdir is not None:
        args.workdir.mkdir(parents=True, exist_ok=True)
        out = run(args.workdir)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            out = run(Path(tmp))
    if args.json:
        print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":  # pragma: no cover
    main()
