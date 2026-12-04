"""Helpers for the N7 tests: the N5 handoff of the two-line PSU BOM (₹244 material for 10 units), N6
customer terms and a fully evidenced N7 finance case.

All figures are fictional and the funding is SIMULATED (never bank-confirmed). The reference case:

    material (N5)        244.00
    development          NRE_DESIGN 1000 + VALIDATION_TESTING 500                    = 1500
    manufacturing        EMS 80 × 10 + TESTING 20 × 10 + FREIGHT lot 150              = 1150
    baseline             244 + 1500 + 1150                                            = 2894.00
    additional           WARRANTY 100 + FINANCING 60 (allowances) + PROGRAM_MGMT 100   =  260
    contingency          5 % × (2894 + 260)                                           =  157.70
    revised cost                                                                      = 3311.70
    revenue              ₹500 × 10                                                    = 5000
    contribution margin  (5000 − 3311.70) / 5000 × 100                                = 33.7660 %
    P_min (25 % target)  3311.70 / 0.75 = 4415.60 project, 441.56 per unit
    cash                 opening 2500, buffer 500 → minimum 1006.00 on 2027-03-05
    stress               material +10 %, other +5 %, receipts +30 days, ₹120 expedite → minimum 556.10
"""
from __future__ import annotations

import copy
from typing import Any, Optional

from n5_support import N5Flow

PID = "PRJ-PSU-120W"
PRD = "PSU-120W"
N7_ART = "PRC-PSU-120W-N7"
FIN_ART = f"FIN-{PID}-N6"


def ev(kind: str = "INTERNAL_ESTIMATE", ref: str = "estimate-sheet-v1", **kw: Any) -> list[dict]:
    return [{"kind": kind, "ref": ref, **kw}]


def cost(cost_id: str, category: str, amount: str, source: str = "INTERNAL", evidence=None, **kw: Any) -> dict:
    return {"cost_id": cost_id, "category": category, "amount": amount, "currency": "INR", "source_node": source,
            "description": f"{category.lower().replace('_', ' ')} for the PSU-120W build", "evidence": evidence or ev(),
            **kw}


def mfg(cost_id: str, category: str, basis: str, unit: str, qty: int, total: Optional[str] = None) -> dict:
    from decimal import Decimal
    return {"cost_id": cost_id, "category": category, "basis": basis, "unit_amount": unit, "quantity": qty,
            "total": total or str(Decimal(unit) * qty), "currency": "INR", "source_node": "N5",
            "description": f"{category.lower()} ({basis.lower()})", "evidence": ev("DOCUMENT_SHA256", "ems-quote.pdf",
                                                                                   sha256="a" * 64)}


def pay(mid: str, ref: str, amount: str, date: str, **kw: Any) -> dict:
    return {"movement_id": mid, "direction": "OUT", "date": date, "amount": amount, "currency": "INR", "cost_ref": ref,
            "counterparty": "supplier" if ref == "MATERIAL" else "project", **kw}


RECEIPTS = [{"movement_id": "R-ADV", "date": "2027-01-10", "amount": "1500", "milestone": "ADVANCE"},
            {"movement_id": "R-DEL", "date": "2027-03-15", "amount": "3500", "milestone": "ON_DELIVERY"}]


class N7Flow(N5Flow):
    # ------------------------------------------------------------------ upstream
    def finance_ready(self) -> dict:
        """N2 → N3 → N5 sourcing handoff released to N6 and N7, N0 source for the finance dossier, N6 terms."""
        _, _, h = self.handed_off()
        self.c.source("SRC-FIN", permitted_use=("COMMERCIAL", "FINANCE"),
                      publisher="ATHENA N7 finance dossiers (internal, nonbinding)")
        self.handoff = h
        self.terms_rec = self.terms()
        return h

    def sourcing_payload(self) -> dict:
        return self.c.get(f"/v1/artifacts/{N7_ART}", "aud").json()["canonical_artifact"]["payload"]

    def n7_revision(self) -> str:
        return next(x["revision"] for x in self.handoff["packages"] if x["target"] == "N7")

    def terms(self, unit_price: str = "500", quantity: int = 10, receipts=None, who: str = "co",
              terms_id: str = "N6T-PSU", expect: int = 201, **kw: Any) -> dict:
        body = {"terms_id": terms_id, "project_id": PID, "prd_id": PRD, "customer_ref": "CUST-0042",
                "currency": "INR", "unit_price": unit_price, "quantity": quantity,
                "payment_terms": "30% advance, balance on delivery", "receipts": receipts or RECEIPTS, **kw}
        r = self.c.post("/v1/n6/terms", who, json=body)
        assert r.status_code == expect, r.text
        return r.json()

    # ------------------------------------------------------------------ N7 case
    def case(self, ref: str = "CASE-1", version: Optional[int] = None, **over: Any) -> dict:
        bom_ref = getattr(self, "_bom_ref", None) or self.sourcing_payload()["bom_ref"]
        self._bom_ref = bom_ref
        body = {
            "case_ref": ref, "prd_id": PRD,
            "sourcing_handoff": {"artifact_id": N7_ART, "revision": self.n7_revision()},
            "n6_terms": {"terms_id": "N6T-PSU", "version": version or self.terms_rec["version"]},
            "release_source_id": "SRC-FIN",
            "development_costs": [cost("NRE-DESIGN", "NRE_DESIGN", "1000", "N3", ev("N0_ARTIFACT", bom_ref)),
                                  cost("VAL-TEST", "VALIDATION_TESTING", "500", "N4")],
            "manufacturing_costs": [mfg("EMS", "EMS_ASSEMBLY", "PER_UNIT", "80", 10),
                                    mfg("TEST", "TESTING", "PER_UNIT", "20", 10),
                                    mfg("FREIGHT", "FREIGHT", "LOT", "150", 1)],
            "allowances": [cost("WARRANTY", "WARRANTY_ALLOWANCE", "100"),
                           cost("FINANCING", "FINANCING_ALLOWANCE", "60")],
            "additional_costs": [cost("PM", "PROGRAM_MANAGEMENT", "100")],
            "contingency_rate": "0.05", "target_margin": "0.25",
            "supplier_payments": [pay("P-MAT", "MATERIAL", "244.00", "2027-01-15"),
                                  pay("P-NRE", "NRE-DESIGN", "1000", "2027-01-20"),
                                  pay("P-PM", "PM", "100", "2027-02-01"),
                                  pay("P-VAL", "VAL-TEST", "500", "2027-02-10"),
                                  pay("P-EMS", "EMS", "800", "2027-02-25"),
                                  pay("P-TEST", "TEST", "200", "2027-02-25"),
                                  pay("P-FRT", "FREIGHT", "150", "2027-03-05"),
                                  pay("P-WAR", "WARRANTY", "100", "2027-03-20"),
                                  pay("P-FIN", "FINANCING", "60", "2027-03-31")],
            "funding": {"opening_cash": "2500", "minimum_cash_buffer": "500", "as_of": "2027-01-01",
                        "currency": "INR", "basis": "SIMULATED", "bank_verified": False,
                        "note": "simulated planning balance"},
            "stress": {"material_escalation_pct": "10", "non_material_escalation_pct": "5", "customer_delay_days": 30,
                       "added_costs": [{"cost_id": "S-EXPEDITE", "amount": "120", "date": "2027-03-01",
                                        "description": "expedite freight"}]},
            "synthetic": False}
        for k, v in over.items():
            body[k] = v
        return copy.deepcopy(body)

    def analyze(self, body: Optional[dict] = None, who: str = "fan", expect: int = 201, pid: str = PID):
        r = self.c.post(f"/v1/n7/projects/{pid}/analyze", who, json=body if body is not None else self.case())
        assert r.status_code == expect, r.text
        return r.json()

    def fin_review(self, sha: str, who: str = "fap", decision: str = "APPROVED", pid: str = PID, **over: Any):
        return self.c.post(f"/v1/n7/projects/{pid}/review", who,
                           json={"assessment_sha256": sha, "decision": decision,
                                 "reason": "figures recomputed and evidence checked", **over})

    def approved(self, **case_over: Any) -> tuple[dict, dict]:
        a = self.analyze(self.case(**case_over))
        assert a["state"] == "INTERNAL_FINANCE_DRAFT_READY", blocking(a)
        r = self.fin_review(a["assessment_sha256"])
        assert r.status_code == 201, r.text
        return a, r.json()

    def n6_assess(self, who: str = "co", pid: str = PID, **kw: Any) -> dict:
        r = self.c.post(f"/v1/n6/projects/{pid}/assess", who, json={"terms_id": "N6T-PSU", **kw})
        assert r.status_code == 201, r.text
        return r.json()


def blocking(a: dict) -> list[tuple[str, str]]:
    return [(f["code"], f["message"]) for f in a["findings"] if f["outcome"] != "INFO"]


def codes(a: dict, outcome: Optional[str] = None) -> set[str]:
    return {f["code"] for f in a["findings"] if outcome is None or f["outcome"] == outcome}
