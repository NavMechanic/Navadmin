"""N8 smoke run on SYNTHETIC data only (temp database and object store, no network, no live streams, no model).

    python scripts/smoke_n8.py [--workdir DIR] [--json]

Chain: N0 → N2 → N3 → N5 → N6 → N7 (``smoke_n7.chain_to_n6``, warranty allowance ₹100) → N8:

    a 4-unit 24 V industrial power-supply cohort (PSU24-SYN-0001 … 0004) built to the N3 BOM, component
    lots traced to the N5-sourced suppliers; one capacitor lot (LOT-C-B) only on unit 0003
    telemetry file: 24 V readings (one in mV), one duplicate, and a 25.20 V reading on 0003 → one
    PROVISIONAL voltage anomaly against the 23.5 … 24.5 V threshold (PRD requirement)
    RMA file: 0003 OUTPUT_VOLTAGE_OUT_OF_SPEC SIMULATED_CONFIRMED ₹180, 0002 NO_FAULT_FOUND ₹40
    → 1 affected unit of 4 = 25.0000 % (a count ratio), service cost ₹220 = 220.0000 % of the allowance

The cohort, imports and analysis run with ``N0_DEMO_API_KEY``; the independent review runs with the
separate ``N0_APPROVER_KEY``. Every figure is FABRICATED ARITHMETIC on a demonstration cohort: not a
measured failure rate, a reliability prediction, a remaining-useful-life estimate or engineering
qualification. All feedback to N2 / N3 / N4 / N5 / N7 is proposal-only.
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

FABRICATED = ("FABRICATED ARITHMETIC: synthetic demonstration cohort — not a measured failure rate, reliability "
              "prediction, RUL estimate or engineering qualification.")


def _smoke_n7():
    spec = importlib.util.spec_from_file_location("smoke_n7", ROOT / "scripts" / "smoke_n7.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def run(workdir: Path) -> dict:
    s7 = _smoke_n7()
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
        up = s7.chain_to_n6(n3, n5, d)
        pid, prd_id = up["project_id"], up["prd_id"]
        print("\nATHENA N8 smoke: SYNTHETIC 4-unit 24 V cohort · " + FABRICATED)
        demo = {"Authorization": f"Bearer {demo_key}"}
        appr = {"Authorization": f"Bearer {approver_key}"}

        def call(method: str, path: str, headers: dict, ok=(200, 201), **kw):
            r = getattr(client, method)(path, headers=headers, **kw)
            if ok and r.status_code not in ok:
                raise SystemExit(f"{method.upper()} {path} → {r.status_code}: {r.text[:800]}")
            return r.json()

        d.call("post", "/v1/sources/register", "demo.steward", json={
            "source_id": "SRC-LIFE-SYN", "tenant_id": "demo", "publisher": "synthetic field telemetry / RMA files",
            "license": "proprietary", "permitted_use": ["LIFECYCLE", "CLOSED_LOOP_FEEDBACK"],
            "data_origin": "SYNTHETIC"})
        d.call("post", "/v1/sources/demo/SRC-LIFE-SYN/approve", "demo.rights",
               json={"decision": "APPROVED", "reason": "synthetic lifecycle demonstration data, internal use"})
        n7pk = up["n5_packages"]["N7"]
        handoff = d.call("get", f"/v1/artifacts/{n7pk['artifact_id']}", "demo.auditor").json()["canonical_artifact"]
        bom_ref = handoff["payload"]["bom_ref"]
        supplier = {ln["line"]: ln["supplier_id"] for ln in handoff["payload"]["lines"]}
        bom = d.call("get", f"/v1/artifacts/{bom_ref.split('@')[0]}", "demo.auditor").json()["canonical_artifact"]
        prd = d.call("get", f"/v1/artifacts/{bom['payload']['prd_ref'].split('@')[0]}", "demo.auditor").json()
        req = next((r["req_id"] for r in prd["canonical_artifact"]["payload"]["requirements"]
                    if r["parameter"] == "output_voltage_v"), None)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        items = [i for i in bom["payload"]["items"] if not i.get("dnp")]
        units = []
        for n in range(1, 5):
            units.append({
                "serial": f"PSU24-SYN-000{n}", "build_lot": "BL-1" if n <= 2 else "BL-2",
                "design_revision": bom["payload"]["design_revision"],
                "manufacturing": {"build_record_id": f"BR-SYN-000{n}", "ems_supplier_id": "SUP-EMS-SYN",
                                  "build_record_sha256": _sha({"unit": n}), "station": "LINE-1",
                                  "built_at": _iso(now - timedelta(days=120))},
                "components": [{"line": i["line"], "mpn": i["mpn"],
                                "lot_code": (("LOT-C-B" if n == 3 else "LOT-C-A") if str(i["mpn"]).startswith("GRM")
                                             else "LOT-L-A"),
                                "supplier_id": supplier[i["line"]], "quantity": max(1, int(i.get("qty") or 1))}
                               for i in items]})
        cohort = call("post", f"/v1/n8/projects/{pid}/cohorts", demo, json={
            "cohort_ref": "PSU24-SYN-COHORT", "prd_id": prd_id, "bom": dict(zip(("artifact_id", "revision"),
                                                                            bom_ref.split("@"))),
            "sourcing": {"artifact_id": n7pk["artifact_id"], "revision": n7pk["revision"]}, "data_origin": "SYNTHETIC",
            "source_id": "SRC-LIFE-SYN", "feedback_source_id": "SRC-LIFE-SYN", "currency": "INR", "units": units,
            "thresholds": [{"quantity": "output_voltage_v", "unit": "V", "low": "23.5", "high": "24.5",
                            "requirement_ref": req}]})
        cid = cohort["cohort_id"]
        print(f"N8.1 cohort {cid}: {cohort['population']} units built to {bom_ref}, lots traced to N5 suppliers "
              f"{sorted(set(supplier.values()))} (by demo-operator)")

        def reading(i, serial, value, unit="V", day=30):
            return {"observation_id": f"OBS-{i:03d}", "serial": serial, "sensor_id": "VOUT",
                    "quantity": "output_voltage_v", "value": value, "unit": unit,
                    "timestamp": _iso(now - timedelta(days=day, hours=-i)), "operating_hours": str(400 + i)}
        obs = [reading(1, "PSU24-SYN-0001", "24.01"), reading(2, "PSU24-SYN-0002", "23.98"),
               reading(3, "PSU24-SYN-0003", "25.20"), reading(4, "PSU24-SYN-0004", "24010", unit="mV"),
               reading(5, "PSU24-SYN-0001", "24.02", day=20), reading(5, "PSU24-SYN-0001", "24.02", day=20)]
        tb = call("post", f"/v1/n8/projects/{pid}/telemetry/import", demo, json={
            "batch_ref": "TB-SYN-1", "cohort_id": cid, "data_origin": "SYNTHETIC", "transport": "FILE_IMPORT",
            "provenance": {"collector_id": "SYN-LOGGER-01", "firmware": "demo", "source_file_sha256": _sha(obs)},
            "received_at": _iso(now - timedelta(hours=2)), "observations": obs})
        print(f"N8.2 telemetry {tb['status']}: {tb['accepted']} accepted, rejected {tb['rejection_counts']}; "
              f"N0 TELEMETRY_BATCH gate {tb['n0']['decision']} ({tb['n0']['artifact']})")
        cases = [{"case_id": "RMA-SYN-1", "serial": "PSU24-SYN-0003",
                  "claim_date": (now - timedelta(days=10)).date().isoformat(),
                  "failure_label": "OUTPUT_VOLTAGE_OUT_OF_SPEC", "symptom": "output drifts high under load",
                  "operating_hours": "520", "diagnostic_status": "SIMULATED_CONFIRMED", "diagnostic_evidence": [],
                  "service_cost": "180", "currency": "INR"},
                 {"case_id": "RMA-SYN-2", "serial": "PSU24-SYN-0002",
                  "claim_date": (now - timedelta(days=8)).date().isoformat(), "failure_label": "INTERMITTENT_SHUTDOWN",
                  "symptom": "customer reported shutdown", "operating_hours": "300",
                  "diagnostic_status": "NO_FAULT_FOUND", "diagnostic_evidence": [], "service_cost": "40",
                  "currency": "INR"}]
        wb = call("post", f"/v1/n8/projects/{pid}/warranty/import", demo, json={
            "batch_ref": "WB-SYN-1", "cohort_id": cid, "data_origin": "SYNTHETIC",
            "source": {"service_partner_id": "SYN-SERVICE", "source_file_sha256": _sha(cases)},
            "received_at": _iso(now - timedelta(hours=1)), "cases": cases})
        print(f"N8.3 warranty {wb['status']}: {wb['accepted']} cases accepted")
        a = call("post", f"/v1/n8/projects/{pid}/analyze", demo, json={"cohort_id": cid})
        an = a["telemetry"]["anomalies"]
        w, n7 = a["warranty"], a["n7_context"]
        for x in an:
            print(f"N8.4 PROVISIONAL anomaly {x['anomaly_id']}: {x['serial']} {x['value']} {x['unit']} outside "
                  f"[{x['low']}, {x['high']}] (deviation {x['deviation']} {x['unit']})")
        conc = [c["group"] for c in a["cohort_analysis"]["concentrations"]]
        print(f"     cohort grouping: flagged units concentrate in {conc} (count ratio, no significance claimed)")
        print(f"     affected units {w['affected_units']} of {a['genealogy']['population']} = "
              f"{w['observed_proportion_pct']} % — fabricated arithmetic, not a measured failure rate")
        print(f"     service cost ₹{w['service_cost_total']} vs N7 illustrative allowance ₹{n7['warranty_allowance']} "
              f"({n7['allowance_ref']}) = {n7['cost_to_allowance_pct']} % (review only)")
        print(f"N8.5 state {a['state']} · engineering qualification {a['engineering_qualification']}")
        for p in a["proposals"]:
            print(f"N8.6 proposal → {p['target_node']} {p['kind']}: {p['title']}")
        bad = call("post", f"/v1/n8/projects/{pid}/review", demo, ok=None, json={
            "assessment_sha256": a["assessment_sha256"], "decision": "APPROVED", "reason": "self-approval attempt"})
        print(f"     review with N0_DEMO_API_KEY → refused ({bad['detail']['code']})")
        rv = call("post", f"/v1/n8/projects/{pid}/review", appr, json={
            "assessment_sha256": a["assessment_sha256"], "decision": "APPROVED",
            "reason": "genealogy, imports and arithmetic checked; synthetic demonstration acknowledged"})
        for pk in rv["packages"]:
            print(f"     {pk['target']} {pk['artifact_id']}@{pk['revision']} N0 {pk['n0_decision']} → {pk['status']} "
                  f"(proposal-only, applied upstream: {pk['applied_upstream']})")
        tr = call("get", f"/v1/n8/projects/{pid}/training-readiness", demo)
        print(f"     training readiness: {tr['status']} ({tr['synthetic_records_excluded']} synthetic records excluded; "
              f"RUL model {tr['models']['rul']})")
        print(f"\n{FABRICATED}\n{a['proposal_scope']}\n{a['gateway_note']}")
        return {"project_id": pid, "cohort_id": cid, "units": cohort["population"], "state": a["state"],
                "provisional_anomalies": len(an), "affected_units": w["affected_units"],
                "observed_proportion_pct": w["observed_proportion_pct"], "service_cost_total": w["service_cost_total"],
                "cost_to_allowance_pct": n7["cost_to_allowance_pct"], "data_origin": a["data_origin"],
                "released_to": [pk["target"] for pk in rv["packages"] if pk["status"] == "RELEASED"],
                "training_readiness": tr["status"], "engineering_qualification": a["engineering_qualification"]}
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
