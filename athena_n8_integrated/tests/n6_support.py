"""Helpers for the N6 v2 tests: a SYNTHETIC tender priced on the N7 reference case (N6T-PSU, 10 × ₹500,
revised project cost ₹3,311.70, SIMULATED cash minimum ₹1,006.00 with a ₹500 buffer → ₹506.00 headroom).

    tender TND-1     CL-ELIG (MANDATORY, ELIGIBILITY, owner cap)   needs DOC-EMD
                     CL-TECH (MANDATORY, TECHNICAL, owner cap)     needs DOC-TCS, PRD R-002 (24 V output)
                     CL-DEL  (PREFERRED, DELIVERY, owner cap)
    documents        DOC-TCS technical compliance sheet, DOC-PRICE price schedule, DOC-EMD EMD declaration
    security         5 % of ₹5,000 + EMD ₹200 = ₹450 ≤ ₹506 headroom

Every tender, declaration, evidence item and approval here is fabricated test data.
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any, Optional

from n5_support import days, iso
from n7_support import PID, N7Flow

SOURCE = "SRC-TENDER-SYN"


def fsha(label: str) -> str:
    return hashlib.sha256(f"synthetic document {label}".encode()).hexdigest()


def clause(cid: str, category: str = "TECHNICAL", requirement: str = "MANDATORY", owner: str = "cap",
           docs: Optional[list[str]] = None, **kw: Any) -> dict:
    return {"clause_id": cid, "category": category, "requirement": requirement, "text": f"synthetic clause {cid}",
            "reviewer_owner": owner, "evidence_required": docs or [], **kw}


def document(doc_id: str, kind: str = "OTHER", links: Optional[list[str]] = None, mandatory: bool = True,
             **kw: Any) -> dict:
    return {"doc_id": doc_id, "title": f"synthetic {doc_id}", "kind": kind, "mandatory": mandatory,
            "linked_clauses": links or [], **kw}


class N6Flow(N7Flow):
    def tender_ready(self) -> None:
        """Reviewed N7 dossier (LIVE) on PID, synthetic / real / non-commercial / unapproved tender sources and an
        N1 MARKET_BATCH opportunity."""
        self.finance_ready()
        self.approved()
        self.c.source(SOURCE, permitted_use=("COMMERCIAL",), data_origin="SYNTHETIC", publisher="synthetic tenders")
        self.c.source("SRC-TENDER-REAL", permitted_use=("COMMERCIAL",), data_origin="REAL", publisher="real tenders")
        self.c.source("SRC-TENDER-FIN", permitted_use=("FINANCE",), data_origin="SYNTHETIC", publisher="finance only")
        self.c.source("SRC-TENDER-NEW", permitted_use=("COMMERCIAL",), data_origin="SYNTHETIC", approve=False,
                      publisher="pending rights review")
        from conftest import tender as n1_notice
        self.c.source()                                                   # SRC-TED for the N1 market batch
        self.c.submit_ok(n1_notice())
        mb = self.c.get("/v1/artifacts/MB-B-1", "aud").json()["canonical_artifact"]
        self.opportunity = f"MB-B-1@{mb['revision']}"
        payload = self.sourcing_payload()
        self.bom_ref = payload["bom_ref"]
        bom = self.c.get(f"/v1/artifacts/{self.bom_ref.split('@')[0]}", "aud").json()["canonical_artifact"]
        self.prd_ref = bom["payload"]["prd_ref"]

    # ------------------------------------------------------------------ N6.1
    def side_terms(self, pid: str, unit_price: str = "500", quantity: int = 10) -> str:
        """Terms for a scratch project (no N7 dossier): tender mechanics without a cost basis."""
        tid = f"N6T-{pid}"
        r = self.c.post("/v1/n6/terms", "co", json={
            "terms_id": tid, "project_id": pid, "prd_id": "PSU-120W", "customer_ref": "BUYER-SYN", "currency": "INR",
            "unit_price": unit_price, "quantity": quantity, "payment_terms": "30% advance, balance on delivery",
            "receipts": [{"movement_id": "R-1", "date": "2027-01-10", "amount": "5000", "milestone": "ON_ORDER"}],
            "synthetic": True})
        assert r.status_code == 201, r.text
        return tid

    def tender_body(self, tender_id: str = "TND-1", terms_id: str = "N6T-PSU", due: float = 30,
                    **over: Any) -> dict:
        body = {"tender_id": tender_id, "title": "SYNTHETIC supply of 10 × 24 V PSUs", "buyer_ref": "BUYER-SYN-01",
                "data_origin": "SYNTHETIC", "source": {"source_id": SOURCE, "document_sha256": fsha("notice")},
                "terms_id": terms_id, "quantity": 10, "currency": "INR", "bid_due_at": iso(days(due)),
                "prep_buffer_days": 3, "performance_security_pct": "5", "emd_amount": "200",
                "clauses": [clause("CL-ELIG", "ELIGIBILITY", docs=["DOC-EMD"]),
                            clause("CL-TECH", docs=["DOC-TCS"], upstream_ref=f"{self.prd_ref}#R-002"),
                            clause("CL-DEL", "DELIVERY", "PREFERRED")],
                "required_documents": [document("DOC-TCS", "TECHNICAL_COMPLIANCE_SHEET", ["CL-TECH"]),
                                       document("DOC-PRICE", "PRICE_SCHEDULE"),
                                       document("DOC-EMD", "EMD_DECLARATION", ["CL-ELIG"])]}
        body.update(over)
        return copy.deepcopy(body)

    def tender_intake(self, body: dict, pid: str = PID, who: str = "co", expect: int = 201) -> dict:
        r = self.c.post(f"/v1/n6/projects/{pid}/tender", who, json=body)
        assert r.status_code == expect, r.text
        return r.json()

    def amend(self, base_sha: str, changes: list[dict], no: int = 1, pid: str = PID, who: str = "co",
              issued: float = -0.5, expect: int = 201, **over: Any) -> dict:
        body = {"amendment_no": no, "base_revision_sha256": base_sha, "issued_at": iso(days(issued)),
                "summary": f"corrigendum {no}", "source_document_sha256": fsha(f"corr-{no}"), "changes": changes,
                **over}
        r = self.c.post(f"/v1/n6/projects/{pid}/tender/amendments", who, json=body)
        assert r.status_code == expect, r.text
        return r.json()

    # ------------------------------------------------------------------ N6.2 / N6.3
    def evidence(self, sha: str, pid: str = PID, who: str = "co", claims=(), checks=(), documents=(),
                 expect: int = 201) -> dict:
        r = self.c.post(f"/v1/n6/projects/{pid}/compliance-matrix", who, json={
            "tender_revision_sha256": sha, "claims": list(claims), "checks": list(checks),
            "documents": list(documents)})
        assert r.status_code == expect, r.text
        return r.json()

    def full_claims(self) -> list[dict]:
        return [{"clause_id": "CL-ELIG", "position": "COMPLIES", "evidence_refs": ["DOC:DOC-EMD"],
                 "declaration": "SYNTHETIC declaration: registered MSE, not debarred"},
                {"clause_id": "CL-TECH", "position": "COMPLIES", "evidence_refs": [self.bom_ref, "DOC:DOC-TCS"]},
                {"clause_id": "CL-DEL", "position": "COMPLIES", "evidence_refs": []}]

    @staticmethod
    def all_documents() -> list[dict]:
        return [{"doc_id": d, "status": "PREPARED", "file_sha256": fsha(d)} for d in ("DOC-TCS", "DOC-PRICE", "DOC-EMD")]

    @staticmethod
    def checks(*cids: str, verified: bool = True) -> list[dict]:
        return [{"clause_id": c, "verified": verified, "note": "synthetic evidence inspected"} for c in cids]

    def matrix(self, pid: str = PID, who: str = "co") -> dict:
        r = self.c.get(f"/v1/n6/projects/{pid}/compliance-matrix", who)
        assert r.status_code == 200, r.text
        return r.json()

    # ------------------------------------------------------------------ N6.4 – N6.6
    def tender_assess(self, pid: str = PID, who: str = "co", terms_id: str = "N6T-PSU") -> dict:
        r = self.c.post(f"/v1/n6/projects/{pid}/assess", who, json={"terms_id": terms_id})
        assert r.status_code == 201, r.text
        return r.json()

    def sensitivity(self, scenarios: list[dict], sha: Optional[str] = None, pid: str = PID, who: str = "co"):
        body: dict = {"scenarios": scenarios}
        if sha:
            body["assessment_sha256"] = sha
        return self.c.post(f"/v1/n6/projects/{pid}/pricing-sensitivity", who, json=body)

    def tender_review(self, a_sha: str, t_sha: str, who: str = "cap", decision: str = "APPROVED", pid: str = PID):
        return self.c.post(f"/v1/n6/projects/{pid}/review", who, json={
            "assessment_sha256": a_sha, "tender_revision_sha256": t_sha, "decision": decision,
            "reason": "matrix, documents and arithmetic checked (synthetic)"})

    def bid_package(self, pid: str = PID, who: str = "co"):
        return self.c.get(f"/v1/n6/projects/{pid}/bid-package", who)


def fcodes(findings: list[dict], outcome: Optional[str] = None) -> set[str]:
    return {f["code"] for f in findings if outcome is None or f["outcome"] == outcome}


def err(r) -> str:
    """Error code of a response (or of an already-decoded error body)."""
    return (r if isinstance(r, dict) else r.json())["detail"]["code"]
