"""N6 API under ``/v1/n6`` — Commercial Intelligence & Government Tender Execution (internal, nonbinding).

12 paths (14 operations). Everything is SYNTHETIC and internal: there is no portal connection, no external
bid submission, no contract signature, no purchase authorisation and no banking.

    POST /intake                                   commercial_operator   N5 SOURCING_HANDOFF → draft bid input
    GET  /bid-inputs/{intake_id}                   readers
    POST /terms                                    commercial_operator   customer price + dated receipts (versioned)
    GET  /terms/{terms_id}                         readers               newest version (or ?version=)
    POST /projects/{pid}/assess                    commercial_operator   margin / P_min on the best cost basis plus,
                                                                         with a tender, N6.1–N6.5 and a SHA-256 seal
    GET  /projects/{pid}/commercial                readers               latest assessment + REASSESSMENT_REQUIRED
    POST /projects/{pid}/tender                    commercial_operator   N6.1 synthetic tender intake
    GET  /projects/{pid}/tender                    readers               current revision + revision history
    POST /projects/{pid}/tender/amendments         commercial_operator   N6.1 numbered corrigendum (hash-locked)
    GET  /projects/{pid}/compliance-matrix         readers               N6.2 / N6.3 clause-by-clause matrix
    POST /projects/{pid}/compliance-matrix         commercial_operator   claims / document status (hash-locked);
                                                   clause reviewer_owner verification of another person's claim
    POST /projects/{pid}/pricing-sensitivity       commercial_operator   N6.5 scenarios (never mutate the quotation)
    POST /projects/{pid}/review                    commercial_approver   N6.6 independent internal review
    GET  /projects/{pid}/bid-package               readers               SHA-256-linked nonbinding proposal manifest
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import APIRouter, Depends, FastAPI

from ..errors import N0Error
from ..security import Principal, principal_dependency
from .commercial import CommercialAssessRequest, CommercialService, CommercialTermsRequest, N6CommercialAssessment, \
    N6Terms
from .service import HandoffIntakeRequest, N6BidInput, N6Service
from .tender import APPROVER_ROLE, TenderService
from .tender_models import (AmendmentEntry, EvidenceSubmission, N6TenderReview, N6TenderReviewRecord,
                            PriceSensitivityRequest, TenderIntake, TenderRevisionRecord)

READERS = ("commercial_operator", APPROVER_ROLE, "procurement_approver", "finance_analyst", "finance_approver",
           "auditor")


def install() -> Callable[[FastAPI], None]:
    def _install(app: FastAPI) -> None:
        svc = N6Service(app.state)
        app.state.n6 = svc
        com = CommercialService(app.state)
        app.state.n6c = com
        tdr = TenderService(app.state)
        app.state.n6t = tdr
        guarded, auth = app.state.guarded, Depends(principal_dependency)
        r = APIRouter(prefix="/v1/n6", tags=["n6"])

        def run(p, event, subject, roles, fn):
            def go():
                if not p.has(*roles):
                    raise N0Error(403, "ROLE_REQUIRED", f"requires one of roles {list(roles)}")
                return fn()
            return guarded(p, event, subject, go)

        @r.post("/intake", status_code=201, response_model=N6BidInput)
        def intake(body: HandoffIntakeRequest, p: Principal = auth) -> N6BidInput:
            return run(p, "N6_INTAKE", f"artifact:{body.artifact_id}@{body.revision}", ("commercial_operator",),
                       lambda: svc.ingest(p, body))

        @r.get("/bid-inputs/{intake_id}")
        def bid_input(intake_id: str, p: Principal = auth) -> dict:
            return run(p, "N6_READ", f"n6_bid_input:{intake_id}", READERS, lambda: svc.view(p.tenant_id, intake_id))

        @r.post("/terms", status_code=201, response_model=N6Terms)
        def terms(body: CommercialTermsRequest, p: Principal = auth) -> N6Terms:
            return run(p, "N6_TERMS", f"n6_terms:{body.terms_id}", ("commercial_operator",),
                       lambda: com.record_terms(p, body))

        @r.get("/terms/{terms_id}")
        def get_terms(terms_id: str, version: Optional[int] = None, p: Principal = auth) -> dict:
            return run(p, "N6_READ", f"n6_terms:{terms_id}", READERS, lambda: com.terms(p.tenant_id, terms_id, version))

        @r.post("/projects/{pid}/assess", status_code=201, response_model=N6CommercialAssessment)
        def assess(pid: str, body: CommercialAssessRequest, p: Principal = auth) -> N6CommercialAssessment:
            return run(p, "N6_ASSESS", f"n6_project:{pid}", ("commercial_operator",), lambda: com.assess(p, pid, body))

        @r.get("/projects/{pid}/commercial")
        def commercial(pid: str, p: Principal = auth) -> dict:
            return run(p, "N6_READ", f"n6_project:{pid}", READERS, lambda: com.view(p.tenant_id, pid))

        # ------------------------------------------------------------------ N6 v2 tender execution
        @r.post("/projects/{pid}/tender", status_code=201, response_model=TenderRevisionRecord)
        def tender_intake(pid: str, body: TenderIntake, p: Principal = auth) -> TenderRevisionRecord:
            return run(p, "N6_TENDER_INTAKE", f"n6_tender:{body.tender_id}", ("commercial_operator",),
                       lambda: tdr.intake(p, pid, body))

        @r.get("/projects/{pid}/tender")
        def tender_view(pid: str, p: Principal = auth) -> dict:
            return run(p, "N6_READ", f"n6_project:{pid}", READERS, lambda: tdr.tender_view(p.tenant_id, pid))

        @r.post("/projects/{pid}/tender/amendments", status_code=201, response_model=TenderRevisionRecord)
        def tender_amend(pid: str, body: AmendmentEntry, p: Principal = auth) -> TenderRevisionRecord:
            return run(p, "N6_TENDER_AMEND", f"n6_project:{pid}", ("commercial_operator",),
                       lambda: tdr.amend(p, pid, body))

        @r.get("/projects/{pid}/compliance-matrix")
        def compliance_matrix(pid: str, p: Principal = auth) -> dict:
            return run(p, "N6_READ", f"n6_project:{pid}", READERS, lambda: tdr.compliance_matrix(p.tenant_id, pid))

        @r.post("/projects/{pid}/compliance-matrix", status_code=201)
        def compliance_evidence(pid: str, body: EvidenceSubmission, p: Principal = auth) -> dict:
            # claims / documents need commercial_operator (checked in the service); checks need the clause owner
            return run(p, "N6_TENDER_EVIDENCE", f"n6_project:{pid}", ("commercial_operator", *READERS),
                       lambda: tdr.submit_evidence(p, pid, body))

        @r.post("/projects/{pid}/pricing-sensitivity", status_code=201)
        def pricing_sensitivity(pid: str, body: PriceSensitivityRequest, p: Principal = auth) -> dict:
            return run(p, "N6_SENSITIVITY", f"n6_project:{pid}", ("commercial_operator", APPROVER_ROLE),
                       lambda: tdr.sensitivity(p, pid, body))

        @r.post("/projects/{pid}/review", status_code=201, response_model=N6TenderReviewRecord)
        def review(pid: str, body: N6TenderReview, p: Principal = auth) -> N6TenderReviewRecord:
            return run(p, "N6_TENDER_REVIEW", f"n6_project:{pid}", (APPROVER_ROLE,), lambda: tdr.review(p, pid, body))

        @r.get("/projects/{pid}/bid-package")
        def bid_package(pid: str, p: Principal = auth) -> dict:
            return run(p, "N6_READ", f"n6_project:{pid}", READERS, lambda: tdr.bid_package(p.tenant_id, pid))

        app.include_router(r)
    return _install
