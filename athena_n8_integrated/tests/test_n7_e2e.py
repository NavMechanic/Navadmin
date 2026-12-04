"""End to end: N0 → N2 → N3 → N5 sourcing handoff → N6 terms → N7 analyze → independent review → N0
FINANCE_DOSSIER (recomputed, released to N6 only) → N6 commercial review on the adjusted project cost."""
from __future__ import annotations

import importlib.util
from decimal import Decimal as D

from n7_support import FIN_ART, PID, blocking


def test_full_chain_to_n6_commercial_review(flow7):
    f = flow7
    f.finance_ready()
    # before N7: N6 only has the N5 material snapshot (ingest the N5 handoff to N6 as a bid input)
    n6_art = next(x for x in f.handoff["packages"] if x["target"] == "N6")
    assert f.c.post("/v1/n6/intake", "co", json={"artifact_id": n6_art["artifact_id"],
                                                 "revision": n6_art["revision"]}).status_code == 201
    basic = f.n6_assess(target_margin="0.25")
    assert basic["cost_basis"] == "N5_BASIC_SNAPSHOT" and basic["status"] == "INDICATIVE_ONLY"
    assert D(basic["project_cost"]) == D("244.00")

    a = f.analyze()
    assert a["state"] == "INTERNAL_FINANCE_DRAFT_READY", blocking(a)
    c = a["cost"]
    assert (D(c["material_baseline"]), D(c["baseline_cost"]), D(c["additional_costs"]), D(c["contingency"]),
            D(c["revised_cost"])) == (D("244.00"), D("2894.00"), D("260"), D("157.70"), D("3311.70"))
    assert D(c["contribution_margin_pct"]) == D("33.7660")
    assert (D(c["p_min_project"]), D(c["p_min_unit"])) == (D("4415.60"), D("441.56"))
    assert (D(a["cash"]["min_balance"]), a["cash"]["min_balance_date"]) == (D("1006.00"), "2027-03-05")
    assert a["cash"]["bank_verified"] is False and a["cash"]["funding_basis"] == "SIMULATED"
    assert D(a["stress"]["min_balance"]) == D("556.10") and a["stress"]["breach"] is False

    # pending review: N6 sees that N7 exists but cannot rely on it yet
    pending = f.n6_assess()
    assert pending["cost_basis"] == "N7_REVIEW_PENDING" and pending["status"] == "FINANCE_REVIEW_PENDING"

    r = f.fin_review(a["assessment_sha256"])
    assert r.status_code == 201, r.text
    d = r.json()["dossier"]
    assert d["status"] == "RELEASED", d
    assert (d["artifact_id"], d["revision"], d["n0_decision"]) == (FIN_ART, "A", "PASS")
    art = f.c.get(f"/v1/artifacts/{FIN_ART}", "aud").json()
    assert art["canonical_artifact"]["artifact_type"] == "FINANCE_DOSSIER"
    assert art["canonical_artifact"]["payload"]["binding"] is False

    h = f.c.get(f"/v1/n7/projects/{PID}/handoff", "co").json()
    assert h["status"] == "LIVE" and h["current"]["version"] == 1 and h["binding"] is False

    # N6 now prices on N7's adjusted project cost
    n6 = f.n6_assess()
    assert n6["cost_basis"] == "N7_REVIEWED_DOSSIER" and n6["status"] == "COMMERCIAL_REVIEW_READY"
    assert D(n6["project_cost"]) == D("3311.70") and D(n6["contribution_margin_pct"]) == D("33.7660")
    assert D(n6["p_min_unit"]) == D("441.56") and D(n6["price_headroom_unit"]) == D("58.44")
    view = f.c.get(f"/v1/n6/projects/{PID}/commercial", "fap").json()
    assert view["live_status"] == "COMMERCIAL_REVIEW_READY" and view["binding"] is False
    assert "NOT_AVAILABLE" in view["bid_release"]

    rep = f.c.get(f"/v1/n7/projects/{PID}/report", "aud").json()
    assert rep["title"] == "N7 Financial Dossier" and rep["live_status"] == "CURRENT"
    assert rep["integrations"] == {"bank": None, "erp": None, "tax_gst": None, "lender_covenants": None}
    assert [e["status"] for e in rep["audit_trail"]][:2] == ["INTERNAL_FINANCE_DRAFT_READY",
                                                              "REVIEW_APPROVED_RELEASED"]


def test_smoke_script_runs(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("smoke_n7", str(__import__("conftest").ROOT / "scripts" /
                                                                   "smoke_n7.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = mod.main(["--workdir", str(tmp_path)])
    assert out["state"] == "INTERNAL_FINANCE_DRAFT_READY"
    assert out["dossier"]["status"] == "RELEASED" and out["n6"]["cost_basis"] == "N7_REVIEWED_DOSSIER"
    assert out["synthetic"] is True and out["bank_verified"] is False
    assert "SIMULATED" in capsys.readouterr().out
