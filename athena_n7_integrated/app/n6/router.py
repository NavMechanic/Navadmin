"""N6 API under ``/v1/n6``. Internal and nonbinding: there is deliberately no bid / tender release.

    POST /intake                         commercial_operator   N5 SOURCING_HANDOFF → draft bid input
    GET  /bid-inputs/{intake_id}         readers
    POST /terms                          commercial_operator   customer price + dated receipts (versioned)
    GET  /terms/{terms_id}               readers               newest version (or ?version=)
    POST /projects/{pid}/assess          commercial_operator   margin / P_min on the best cost basis
    GET  /projects/{pid}/commercial      readers               latest assessment + REASSESSMENT_REQUIRED status
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import APIRouter, Depends, FastAPI

from ..errors import N0Error
from ..security import Principal, principal_dependency
from .commercial import CommercialAssessRequest, CommercialService, CommercialTermsRequest, N6CommercialAssessment, \
    N6Terms
from .service import HandoffIntakeRequest, N6BidInput, N6Service

READERS = ("commercial_operator", "procurement_approver", "finance_analyst", "finance_approver", "auditor")


def install() -> Callable[[FastAPI], None]:
    def _install(app: FastAPI) -> None:
        svc = N6Service(app.state)
        app.state.n6 = svc
        com = CommercialService(app.state)
        app.state.n6c = com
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

        app.include_router(r)
    return _install
