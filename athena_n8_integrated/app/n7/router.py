"""N7 API under ``/v1/n7``.

    POST /intake                          finance_operator    N5 handoff → draft material cost record
    GET  /cost-records/{intake_id}        readers
    POST /projects/{pid}/analyze          finance_analyst     N7.1–N7.5 → assessment (BLOCK / REWORK / READY)
    GET  /projects/{pid}/assessment       readers             latest assessment + live (CURRENT / STALE) status
    GET  /projects/{pid}/preview          readers             unreleased dossier draft and what blocks review
    POST /projects/{pid}/review           finance_approver    exact assessment hash; approval releases to N6
    GET  /projects/{pid}/report           readers             N7 Financial Dossier report (JSON export)
    GET  /projects/{pid}/handoff          readers             versioned, nonbinding N7 → N6 handoff
    POST /projects/{pid}/feedback         analyst / approver  correction notes; never alter an assessment
    GET  /health                          public
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import APIRouter, Depends, FastAPI

from ..errors import N0Error
from ..n6.service import HandoffIntakeRequest
from ..security import Principal, principal_dependency
from .config import N7Settings
from .finance import FinanceService
from .models import FeedbackRequest, FinanceCaseRequest, FinanceReviewRequest, N7Assessment, N7FeedbackRecord, N7Review
from .service import N7CostRecord, N7Service

READERS = ("finance_operator", "finance_analyst", "finance_approver", "commercial_operator", "procurement_approver",
           "auditor")


def install(settings: Optional[N7Settings] = None) -> Callable[[FastAPI], None]:
    def _install(app: FastAPI) -> None:
        svc = N7Service(app.state)
        app.state.n7 = svc
        fin = FinanceService(app.state, settings or N7Settings.from_env())
        app.state.n7f = fin
        app.state.n6c.attach_finance(fin)
        guarded, auth = app.state.guarded, Depends(principal_dependency)
        r = APIRouter(prefix="/v1/n7", tags=["n7"])

        def run(p, event, subject, roles, fn):
            def go():
                if not p.has(*roles):
                    raise N0Error(403, "ROLE_REQUIRED", f"requires one of roles {list(roles)}")
                return fn()
            return guarded(p, event, subject, go)

        @r.post("/intake", status_code=201, response_model=N7CostRecord)
        def intake(body: HandoffIntakeRequest, p: Principal = auth) -> N7CostRecord:
            return run(p, "N7_INTAKE", f"artifact:{body.artifact_id}@{body.revision}", ("finance_operator",),
                       lambda: svc.ingest(p, body))

        @r.get("/cost-records/{intake_id}")
        def cost_record(intake_id: str, p: Principal = auth) -> dict:
            return run(p, "N7_READ", f"n7_cost_record:{intake_id}", READERS, lambda: svc.view(p.tenant_id, intake_id))

        @r.post("/projects/{pid}/analyze", status_code=201, response_model=N7Assessment)
        def analyze(pid: str, body: FinanceCaseRequest, p: Principal = auth) -> N7Assessment:
            return run(p, "N7_ANALYZE", f"n7_project:{pid}", ("finance_analyst",), lambda: fin.analyze(p, pid, body))

        @r.get("/projects/{pid}/assessment")
        def assessment(pid: str, p: Principal = auth) -> dict:
            return run(p, "N7_READ", f"n7_project:{pid}", READERS, lambda: fin.assessment(p.tenant_id, pid))

        @r.get("/projects/{pid}/preview")
        def preview(pid: str, p: Principal = auth) -> dict:
            return run(p, "N7_READ", f"n7_project:{pid}", READERS, lambda: fin.preview(p.tenant_id, pid))

        @r.post("/projects/{pid}/review", status_code=201, response_model=N7Review)
        def review(pid: str, body: FinanceReviewRequest, p: Principal = auth) -> N7Review:
            return run(p, "N7_REVIEW", f"n7_project:{pid}", ("finance_approver",), lambda: fin.review(p, pid, body))

        @r.get("/projects/{pid}/report")
        def report(pid: str, p: Principal = auth) -> dict:
            return run(p, "N7_READ", f"n7_project:{pid}", READERS, lambda: fin.report(p.tenant_id, pid))

        @r.get("/projects/{pid}/handoff")
        def handoff(pid: str, p: Principal = auth) -> dict:
            return run(p, "N7_READ", f"n7_project:{pid}", READERS, lambda: fin.handoff(p.tenant_id, pid))

        @r.post("/projects/{pid}/feedback", status_code=201, response_model=N7FeedbackRecord)
        def feedback(pid: str, body: FeedbackRequest, p: Principal = auth) -> N7FeedbackRecord:
            return run(p, "N7_FEEDBACK", f"n7_project:{pid}", ("finance_analyst", "finance_approver"),
                       lambda: fin.feedback(p, pid, body))

        @r.get("/health")
        def health() -> dict:
            return fin.health()

        app.include_router(r)
    return _install
