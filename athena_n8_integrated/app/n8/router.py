"""N8 API under ``/v1/n8`` — exactly 15 endpoints.

    POST /intake                                    lifecycle_operator   N4 VERIFICATION_RELEASE → test evidence
    GET  /units/{serial}                            readers              unit genealogy (N4 records + cohorts)
    GET  /monitors                                  readers              telemetry monitors from N4 limits
    POST /projects/{pid}/cohorts                    lifecycle_analyst    N8.1 cohort + unit / component genealogy
    GET  /projects/{pid}/cohorts/{cohort_id}        readers              genealogy, imports
    POST /projects/{pid}/telemetry/import           lifecycle_analyst    N8.2 file import → N0 TELEMETRY_BATCH gate
    POST /projects/{pid}/warranty/import            lifecycle_analyst    N8.3 warranty / RMA cases
    POST /projects/{pid}/analyze                    lifecycle_analyst    N8.4 / N8.5 assessment
    GET  /projects/{pid}/assessment                 readers              latest assessment, CURRENT / STALE
    POST /projects/{pid}/review                     lifecycle_reviewer   exact hash → proposal-only N0 releases
    GET  /projects/{pid}/report                     readers              internal lifecycle report (JSON export)
    GET  /projects/{pid}/handoff                    readers              proposal-only packages per target node
    POST /projects/{pid}/feedback                   analyst / reviewer   human CAPA / engineering recommendation
    POST /projects/{pid}/ai-proposals/validate      analyst / reviewer   untrusted AI hypothesis batch validation
    GET  /projects/{pid}/training-readiness         readers              dataset readiness (no model is trained)
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import APIRouter, Depends, FastAPI

from ..errors import N0Error
from ..security import Principal, principal_dependency
from .config import N8Settings
from .lifecycle import AnalyzeRequest, LifecycleService
from .models import (CohortCreate, N8Assessment, N8Cohort, N8Feedback, N8FeedbackRecord, N8ImportBatch, N8Review,
                     N8ReviewRecord, TelemetryBatch, UntrustedProposalBatch, WarrantyBatch)
from .service import N8Intake, N8IntakeRequest, N8Service

READERS = ("lifecycle_operator", "lifecycle_analyst", "lifecycle_reviewer", "auditor", "test_authority",
           "quality_lead")
WRITERS = ("lifecycle_analyst",)
ANALYSTS_OR_REVIEWERS = ("lifecycle_analyst", "lifecycle_reviewer")


def install(settings: Optional[N8Settings] = None) -> Callable[[FastAPI], None]:
    def _install(app: FastAPI) -> None:
        svc = N8Service(app.state)
        app.state.n8 = svc
        life = LifecycleService(app.state, settings or N8Settings.from_env())
        app.state.n8l = life
        guarded, auth = app.state.guarded, Depends(principal_dependency)
        r = APIRouter(prefix="/v1/n8", tags=["n8"])

        def run(p, event, subject, roles, fn):
            def go():
                if not p.has(*roles):
                    raise N0Error(403, "ROLE_REQUIRED", f"requires one of roles {list(roles)}")
                return fn()
            return guarded(p, event, subject, go)

        # ---- N4 test evidence (kept from the minimal receiver) ------------------------------
        @r.post("/intake", status_code=201, response_model=N8Intake)
        def intake(body: N8IntakeRequest, p: Principal = auth) -> N8Intake:
            return run(p, "N8_INTAKE", f"artifact:{body.artifact_id}@{body.revision}", ("lifecycle_operator",),
                       lambda: svc.ingest(p, body))

        @r.get("/units/{serial}")
        def unit(serial: str, p: Principal = auth) -> dict:
            def go() -> dict:
                try:
                    out = svc.unit(p.tenant_id, serial)
                except N0Error as err:
                    if err.code != "UNIT_NOT_FOUND":
                        raise
                    out = {"unit_serial": serial, "history": []}
                out["cohorts"] = life.unit_cohorts(p.tenant_id, serial)
                if not out["history"] and not out["cohorts"]:
                    raise N0Error(404, "UNIT_NOT_FOUND", f"{serial} has no N8 genealogy")
                return out
            return run(p, "N8_READ", f"unit:{serial}", READERS, go)

        @r.get("/monitors")
        def monitors(p: Principal = auth) -> list[dict]:
            return run(p, "N8_READ", "n8_monitors", READERS, lambda: svc.monitors(p.tenant_id))

        # ---- N8.1 genealogy -----------------------------------------------------------------
        @r.post("/projects/{pid}/cohorts", status_code=201, response_model=N8Cohort)
        def create_cohort(pid: str, body: CohortCreate, p: Principal = auth) -> N8Cohort:
            return run(p, "N8_COHORT", f"n8_project:{pid}", WRITERS, lambda: life.create_cohort(p, pid, body))

        @r.get("/projects/{pid}/cohorts/{cohort_id}")
        def cohort(pid: str, cohort_id: str, p: Principal = auth) -> dict:
            return run(p, "N8_READ", f"n8_cohort:{cohort_id}", READERS,
                       lambda: life.cohort_view(p.tenant_id, pid, cohort_id))

        # ---- N8.2 / N8.3 imports ------------------------------------------------------------
        @r.post("/projects/{pid}/telemetry/import", status_code=201, response_model=N8ImportBatch)
        def telemetry_import(pid: str, body: TelemetryBatch, p: Principal = auth) -> N8ImportBatch:
            return run(p, "N8_TELEMETRY_IMPORT", f"n8_project:{pid}", WRITERS,
                       lambda: life.import_telemetry(p, pid, body))

        @r.post("/projects/{pid}/warranty/import", status_code=201, response_model=N8ImportBatch)
        def warranty_import(pid: str, body: WarrantyBatch, p: Principal = auth) -> N8ImportBatch:
            return run(p, "N8_WARRANTY_IMPORT", f"n8_project:{pid}", WRITERS,
                       lambda: life.import_warranty(p, pid, body))

        # ---- N8.4 / N8.5 assessment ---------------------------------------------------------
        @r.post("/projects/{pid}/analyze", status_code=201, response_model=N8Assessment)
        def analyze(pid: str, body: AnalyzeRequest, p: Principal = auth) -> N8Assessment:
            return run(p, "N8_ANALYZE", f"n8_project:{pid}", WRITERS, lambda: life.analyze(p, pid, body))

        @r.get("/projects/{pid}/assessment")
        def assessment(pid: str, p: Principal = auth) -> dict:
            return run(p, "N8_READ", f"n8_project:{pid}", READERS, lambda: life.assessment(p.tenant_id, pid))

        # ---- N8.6 review, report, handoff, feedback -----------------------------------------
        @r.post("/projects/{pid}/review", status_code=201, response_model=N8ReviewRecord)
        def review(pid: str, body: N8Review, p: Principal = auth) -> N8ReviewRecord:
            return run(p, "N8_REVIEW", f"n8_project:{pid}", ("lifecycle_reviewer",), lambda: life.review(p, pid, body))

        @r.get("/projects/{pid}/report")
        def report(pid: str, p: Principal = auth) -> dict:
            return run(p, "N8_READ", f"n8_project:{pid}", READERS, lambda: life.report(p.tenant_id, pid))

        @r.get("/projects/{pid}/handoff")
        def handoff(pid: str, p: Principal = auth) -> dict:
            return run(p, "N8_READ", f"n8_project:{pid}", READERS, lambda: life.handoff(p.tenant_id, pid))

        @r.post("/projects/{pid}/feedback", status_code=201, response_model=N8FeedbackRecord)
        def feedback(pid: str, body: N8Feedback, p: Principal = auth) -> N8FeedbackRecord:
            return run(p, "N8_FEEDBACK", f"n8_project:{pid}", ANALYSTS_OR_REVIEWERS,
                       lambda: life.feedback(p, pid, body))

        # ---- AI boundary and readiness ------------------------------------------------------
        @r.post("/projects/{pid}/ai-proposals/validate")
        def ai_validate(pid: str, body: UntrustedProposalBatch, p: Principal = auth) -> dict:
            return run(p, "N8_AI_VALIDATE", f"n8_project:{pid}", ANALYSTS_OR_REVIEWERS,
                       lambda: life.validate_ai(p, pid, body))

        @r.get("/projects/{pid}/training-readiness")
        def training_readiness(pid: str, p: Principal = auth) -> dict:
            return run(p, "N8_READ", f"n8_project:{pid}", READERS, lambda: life.training_readiness(p.tenant_id, pid))

        app.include_router(r)
    return _install
