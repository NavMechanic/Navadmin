"""N8 lifecycle service: cohorts → imports (N0 telemetry gate) → assessment → independent review →
N0-checked, proposal-only LIFECYCLE_FEEDBACK to N2 / N3 / N4 / N5 / N7.

    cohorts     N8.1 genealogy pinned to an N3 BOM_RELEASE (N0 PASS, this project), optional N5 handoff,
                N4 VERIFICATION_RELEASE test references; one cohort per serial; SYNTHETIC or PRODUCTION
                only, matching the N0 source's data_origin (never MIXED).
    imports     N8.2 telemetry: per-reading checks, then the accepted readings pass N0's TELEMETRY_BATCH
                gate (or the batch is REFUSED). N8.3 warranty: per-case checks. Batches must match the
                cohort's data_origin; the same vendor file (SHA-256) is accepted once.
    analyze     N8.4 / N8.5 via ``engine.py``; the assessment pins every input and is SHA-256 sealed.
    review      a lifecycle_reviewer who prepared nothing quotes the exact assessment hash. Approval
                submits one LIFECYCLE_FEEDBACK per target node to N0 and releases it to that node only.
    feedback    human CAPA / engineering recommendations, evidence-checked, travel with the next approval.
    AI          ``ai_guard.validate`` records untrusted hypothesis batches; nothing is routed.

No live MQTT / OPC UA / MES ingestion, no live inference, no RUL model and no upstream mutation: N8
only publishes proposals through N0; upstream nodes decide.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from ..errors import N0Error
from ..governance import record_approval, release_handoff
from ..models import (PROPOSAL_ONLY_LABEL, SYNTHETIC_LIFECYCLE_LABEL, ApprovalRequest, Artifact, EvaluateRequest,
                      HandoffReleaseRequest)
from ..n5.service import _next_revision
from ..repository import Repository, dump, new_id
from ..rules import (canonical_json, normalize_revision, parameter_dimension, sha256_hex, to_canonical,
                     unique_affected_units)
from ..security import Principal
from ..units import UnitError
from . import N8_VERSION, ai_guard, engine
from .config import N8Settings
from .db import (N8AiValidationRow, N8AssessmentRow, N8CohortRow, N8CohortUnitRow, N8FeedbackPackageRow,
                 N8HumanFeedbackRow, N8ImportBatchRow, N8LifecycleEventRow, N8ReviewRow)
from .models import (GATEWAY_NOTE, CohortCreate, N8Assessment, N8Cohort, N8Feedback, N8FeedbackRecord, N8ImportBatch,
                     N8Review, N8ReviewRecord, TelemetryBatch, UntrustedProposalBatch, WarrantyBatch)

REVIEWER_ROLE = "lifecycle_reviewer"
FEEDBACK_KIND = {"CAPA": "CAPA", "ENGINEERING_RECOMMENDATION": "ENGINEERING_CHANGE_PROPOSAL",
                 "TEST_RECOMMENDATION": "TEST_IMPROVEMENT", "SUPPLIER_RECOMMENDATION": "SUPPLIER_INVESTIGATION",
                 "COST_REVIEW": "WARRANTY_COST_REVIEW"}
ORIGIN_FOR_SOURCE = {"SYNTHETIC": "SYNTHETIC", "REAL": "PRODUCTION"}


class AnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", title="N8AnalyzeRequest")
    cohort_id: str


def _hash(model, field: str) -> str:
    return sha256_hex(canonical_json({k: v for k, v in dump(model).items() if k != field}))


def _split(ref: str) -> tuple[str, str]:
    aid, _, rev = ref.partition("@")
    return aid, normalize_revision(rev) or rev


class LifecycleService:
    def __init__(self, state, settings: N8Settings) -> None:
        self.state, self.db, self.store, self.clock = state, state.db, state.store, state.clock
        self.pipeline, self.settings = state.pipeline, settings

    # ==========================================================================================
    # helpers
    # ==========================================================================================
    @staticmethod
    def _svc(p: Principal) -> Principal:
        return Principal(principal_id=f"svc-n8@{p.tenant_id}", tenant_id=p.tenant_id, roles=["node_service"],
                         assigned_roles=["service"], nodes=["N8"], clearance=p.clearance, auth_method="internal")

    @staticmethod
    def _audit(s, p: Principal, event_type: str, subject: str, details: dict) -> None:
        Repository(s).append_audit(tenant_id=p.tenant_id, event_type=event_type, actor_id=p.principal_id,
                                   actor_roles=p.roles, subject=subject, details=details)

    def _event(self, s, tenant: str, project_id: str, subject: str, status: str, actor: str, **details: Any) -> None:
        s.add(N8LifecycleEventRow(event_id=new_id("N8E"), tenant_id=tenant, project_id=project_id, subject=subject,
                                  status=status, record={"subject": subject, "status": status, "actor": actor,
                                                         "at": self.clock().isoformat(), **details}))
        s.flush()

    def _source(self, tenant: str, source_id: str):
        with self.db.session() as s:
            return Repository(s).get_source(tenant, source_id)

    def _cohort(self, tenant: str, project_id: str, cohort_id: str) -> N8Cohort:
        with self.db.session() as s:
            row = s.get(N8CohortRow, cohort_id)
            if row is None or row.tenant_id != tenant or row.project_id != project_id:
                raise N0Error(404, "COHORT_NOT_FOUND", f"{cohort_id} is not a cohort of project {project_id}")
            return N8Cohort.model_validate(row.record)

    def _cohorts(self, tenant: str, project_id: str) -> list[N8Cohort]:
        with self.db.session() as s:
            return [N8Cohort.model_validate(r.record) for r in s.scalars(
                select(N8CohortRow).where(N8CohortRow.tenant_id == tenant, N8CohortRow.project_id == project_id)
                .order_by(N8CohortRow.created_at))]

    def _batches(self, tenant: str, cohort_id: str, kind: Optional[str] = None) -> list[N8ImportBatch]:
        with self.db.session() as s:
            q = select(N8ImportBatchRow).where(N8ImportBatchRow.tenant_id == tenant,
                                               N8ImportBatchRow.cohort_id == cohort_id)
            if kind:
                q = q.where(N8ImportBatchRow.kind == kind)
            return [N8ImportBatch.model_validate(r.record) for r in s.scalars(q.order_by(N8ImportBatchRow.created_at))]

    def _assessments(self, tenant: str, project_id: str) -> list[N8Assessment]:
        with self.db.session() as s:
            return [N8Assessment.model_validate(r.record) for r in s.scalars(
                select(N8AssessmentRow).where(N8AssessmentRow.tenant_id == tenant,
                                              N8AssessmentRow.project_id == project_id)
                .order_by(N8AssessmentRow.created_at, N8AssessmentRow.assessment_id))]

    def _latest(self, tenant: str, project_id: str) -> N8Assessment:
        rows = self._assessments(tenant, project_id)
        if not rows:
            raise N0Error(404, "NO_ASSESSMENT", f"project {project_id} has no N8 lifecycle assessment")
        return rows[-1]

    def _reviews(self, tenant: str, assessment_id: str) -> list[N8ReviewRecord]:
        with self.db.session() as s:
            return [N8ReviewRecord.model_validate(r.record) for r in s.scalars(
                select(N8ReviewRow).where(N8ReviewRow.tenant_id == tenant, N8ReviewRow.assessment_id == assessment_id)
                .order_by(N8ReviewRow.created_at))]

    def _feedback(self, tenant: str, assessment_id: str) -> list[N8FeedbackRecord]:
        with self.db.session() as s:
            return [N8FeedbackRecord.model_validate(r.record) for r in s.scalars(
                select(N8HumanFeedbackRow).where(N8HumanFeedbackRow.tenant_id == tenant,
                                                 N8HumanFeedbackRow.assessment_id == assessment_id)
                .order_by(N8HumanFeedbackRow.created_at))]

    def _events(self, tenant: str, project_id: str) -> list[dict]:
        with self.db.session() as s:
            return [r.record for r in s.scalars(
                select(N8LifecycleEventRow).where(N8LifecycleEventRow.tenant_id == tenant,
                                                  N8LifecycleEventRow.project_id == project_id)
                .order_by(N8LifecycleEventRow.created_at, N8LifecycleEventRow.event_id))]

    def _artifact_payload(self, tenant: str, ref: str, artifact_type: str) -> tuple[Any, dict]:
        aid, rev = _split(ref)
        with self.db.session() as s:
            repo = Repository(s)
            row = repo.get_artifact(tenant, aid, rev)
            d = repo.latest_decision(tenant, aid, rev) if row else None
            if row is None or row.artifact_type != artifact_type or d is None or d.decision != "PASS":
                raise N0Error(409, f"NOT_A_PASSED_{artifact_type}", f"{ref} is not an N0 PASS {artifact_type}")
            return row, (row.canonical or {}).get("payload") or {}

    def _check_source(self, tenant: str, source_id: str, purpose: str, origin: str) -> None:
        src = self._source(tenant, source_id)
        if src is None or src.approval_status != "APPROVED":
            raise N0Error(409, "SOURCE_NOT_APPROVED", f"N0 source {source_id} is not APPROVED")
        if purpose not in src.permitted_use:
            raise N0Error(409, "SOURCE_PURPOSE_NOT_PERMITTED", f"{source_id} does not permit {purpose}")
        if ORIGIN_FOR_SOURCE.get(src.data_origin) != origin:
            raise N0Error(409, "SYNTHETIC_ORIGIN_MISMATCH", f"{source_id} is {src.data_origin}; a {origin} cohort "
                                                            "needs a matching source (MIXED sources are refused)")

    # ==========================================================================================
    # N8.1 cohorts and genealogy
    # ==========================================================================================
    def create_cohort(self, p: Principal, project_id: str, req: CohortCreate) -> N8Cohort:
        t = p.tenant_id
        serials = [u.serial for u in req.units]
        dup = sorted({x for x in serials if serials.count(x) > 1})
        if dup:
            raise N0Error(422, "DUPLICATE_SERIAL", f"serials appear more than once: {dup}")
        for th in req.thresholds:
            try:
                dim = to_canonical(Decimal(1), th.unit)[2]
            except UnitError as exc:
                raise N0Error(422, "THRESHOLD_UNIT_INVALID", str(exc)) from exc
            want = parameter_dimension(th.quantity)
            if want is not None and dim != want:
                raise N0Error(422, "THRESHOLD_UNIT_INVALID", f"{th.quantity} needs a {want} unit, not {th.unit}")
            if th.low is not None and th.high is not None and th.low > th.high:
                raise N0Error(422, "THRESHOLD_UNIT_INVALID", f"{th.quantity}: low > high")
        self._check_source(t, req.source_id, "LIFECYCLE", req.data_origin)
        self._check_source(t, req.feedback_source_id, "CLOSED_LOOP_FEEDBACK", req.data_origin)
        bom_row, bom = self._artifact_payload(t, f"{req.bom.artifact_id}@{req.bom.revision}", "BOM_RELEASE")
        if bom_row.project_id != project_id:
            raise N0Error(409, "PROJECT_MISMATCH", f"{bom_row.artifact_id} belongs to project {bom_row.project_id}")
        if _split(str(bom.get("prd_ref")))[0] != f"PRD-{req.prd_id}":
            raise N0Error(409, "PRD_MISMATCH", f"the BOM was released for {bom.get('prd_ref')}, not {req.prd_id}")
        bom_ref = f"{bom_row.artifact_id}@{bom_row.revision}"
        wanted = sorted({th.requirement_ref for th in req.thresholds if th.requirement_ref})
        if wanted:
            _, prd = self._artifact_payload(t, str(bom.get("prd_ref")), "PRD")
            known = {r.get("req_id") for r in prd.get("requirements") or []}
            missing = [w for w in wanted if w not in known]
            if missing:
                raise N0Error(422, "REQUIREMENT_NOT_FOUND", f"thresholds cite requirements {missing} that are not in "
                                                            f"{bom.get('prd_ref')}")
        sourcing_ref = None
        if req.sourcing is not None:
            s_row, s_pl = self._artifact_payload(t, f"{req.sourcing.artifact_id}@{req.sourcing.revision}",
                                                 "SOURCING_HANDOFF")
            if s_pl.get("bom_ref") != bom_ref:
                raise N0Error(409, "SOURCING_BOM_MISMATCH", f"the N5 handoff costed {s_pl.get('bom_ref')}, not {bom_ref}")
            sourcing_ref = f"{s_row.artifact_id}@{s_row.revision}"
        body = req.model_dump(mode="json")
        with self.db.session() as s:
            if s.scalars(select(N8CohortRow).where(N8CohortRow.tenant_id == t, N8CohortRow.project_id == project_id,
                                                   N8CohortRow.cohort_ref == req.cohort_ref)).first():
                raise N0Error(409, "DUPLICATE_COHORT", f"cohort {req.cohort_ref} already exists in {project_id}")
            taken = sorted(r.serial for r in s.scalars(select(N8CohortUnitRow).where(
                N8CohortUnitRow.tenant_id == t, N8CohortUnitRow.serial.in_(serials))))
            if taken:
                raise N0Error(409, "SERIAL_ALREADY_REGISTERED", f"serials already in another cohort: {taken}")
            c = N8Cohort(cohort_id=new_id("N8C"), tenant_id=t, project_id=project_id,
                         cohort_sha256=sha256_hex(canonical_json(body)), request=body, bom_ref=bom_ref,
                         bom_design_revision=bom.get("design_revision"), sourcing_ref=sourcing_ref,
                         population=len(serials), data_origin=req.data_origin,
                         data_label=SYNTHETIC_LIFECYCLE_LABEL if req.data_origin == "SYNTHETIC" else None,
                         created_by=p.principal_id, created_at=self.clock())
            s.add(N8CohortRow(cohort_id=c.cohort_id, tenant_id=t, project_id=project_id, cohort_ref=req.cohort_ref,
                              record=dump(c)))
            for serial in serials:
                s.add(N8CohortUnitRow(tenant_id=t, serial=serial, cohort_id=c.cohort_id, project_id=project_id))
            repo = Repository(s)
            repo.add_edge(t, f"artifact:{bom_ref}", f"n8_cohort:{c.cohort_id}", "BUILT_TO", node="N8")
            if sourcing_ref:
                repo.add_edge(t, f"artifact:{sourcing_ref}", f"n8_cohort:{c.cohort_id}", "SOURCED_BY", node="N8")
            for serial in serials:
                repo.add_edge(t, f"n8_cohort:{c.cohort_id}", f"unit:{serial}", "GENEALOGY", node="N8")
            self._event(s, t, project_id, f"cohort:{c.cohort_id}", "CREATED", p.principal_id,
                        population=c.population, data_origin=c.data_origin)
            self._audit(s, p, "N8_COHORT_CREATED", f"n8_cohort:{c.cohort_id}",
                        {"project_id": project_id, "bom_ref": bom_ref, "units": len(serials),
                         "data_origin": req.data_origin})
        return c

    def cohort_view(self, tenant: str, project_id: str, cohort_id: str) -> dict:
        c = self._cohort(tenant, project_id, cohort_id)
        batches = self._batches(tenant, cohort_id)
        return {"cohort": dump(c), "units": [
            {"serial": u["serial"], "build_lot": u["build_lot"], "design_revision": u["design_revision"],
             "build_record_id": u["manufacturing"]["build_record_id"], "built_at": u["manufacturing"]["built_at"],
             "components": u["components"], "test_refs": u.get("test_refs") or []} for u in c.request["units"]],
            "imports": [{"batch_id": b.batch_id, "kind": b.kind, "batch_ref": b.batch_ref, "status": b.status,
                         "accepted": b.accepted, "rejected": b.rejected, "rejection_counts": b.rejection_counts,
                         "n0": b.n0} for b in batches],
            "data_origin": c.data_origin, "data_label": c.data_label}

    def unit_cohorts(self, tenant: str, serial: str) -> list[dict]:
        with self.db.session() as s:
            row = s.get(N8CohortUnitRow, (tenant, serial))
            if row is None:
                return []
            c = N8Cohort.model_validate(s.get(N8CohortRow, row.cohort_id).record)
        u = next(x for x in c.request["units"] if x["serial"] == serial)
        return [{"cohort_id": c.cohort_id, "project_id": c.project_id, "bom_ref": c.bom_ref,
                 "sourcing_ref": c.sourcing_ref, "data_origin": c.data_origin, "data_label": c.data_label,
                 "genealogy": u}]

    # ==========================================================================================
    # N8.2 / N8.3 imports
    # ==========================================================================================
    def _import_guard(self, p: Principal, project_id: str, cohort_id: str, origin: str, sha: str, kind: str,
                      received_at) -> N8Cohort:
        c = self._cohort(p.tenant_id, project_id, cohort_id)
        if origin != c.data_origin:
            raise N0Error(409, "DATA_ORIGIN_MISMATCH", f"a {origin} batch cannot enter the {c.data_origin} cohort "
                                                       f"{cohort_id}: synthetic and production data never mix")
        if received_at.tzinfo is None or received_at - self.clock() > engine.CLOCK_SKEW:
            raise N0Error(422, "RECEIVED_AT_INVALID", "received_at needs a time zone and cannot be in the future")
        src = self._source(p.tenant_id, c.request["source_id"])
        if src is None or src.approval_status != "APPROVED":
            raise N0Error(409, "SOURCE_RIGHTS_REVOKED", f"N0 source {c.request['source_id']} is no longer APPROVED")
        if any(b.source_file_sha256 == sha for b in self._batches(p.tenant_id, cohort_id, kind)):
            raise N0Error(409, "DUPLICATE_BATCH", f"this {kind.lower()} file (sha256 {sha[:12]}…) was already imported")
        return c

    def _store_batch(self, p: Principal, c: N8Cohort, b: N8ImportBatch) -> None:
        with self.db.session() as s:
            s.add(N8ImportBatchRow(batch_id=b.batch_id, tenant_id=p.tenant_id, project_id=c.project_id,
                                   cohort_id=c.cohort_id, kind=b.kind, source_file_sha256=b.source_file_sha256,
                                   record=dump(b)))
            Repository(s).add_edge(p.tenant_id, f"source:{c.request['source_id']}", f"n8_batch:{b.batch_id}",
                                   "SUPPLIED", sha256=b.source_file_sha256)
            self._event(s, p.tenant_id, c.project_id, f"batch:{b.batch_id}", f"{b.kind}_{b.status}", p.principal_id,
                        accepted=b.accepted, rejected=b.rejected)
            self._audit(s, p, f"N8_{b.kind}_IMPORTED", f"n8_batch:{b.batch_id}",
                        {"cohort_id": c.cohort_id, "status": b.status, "accepted": b.accepted, "rejected": b.rejected,
                         "n0_decision": (b.n0 or {}).get("decision")})

    def import_telemetry(self, p: Principal, project_id: str, req: TelemetryBatch) -> N8ImportBatch:
        if req.transport != "FILE_IMPORT":
            raise N0Error(422, "LIVE_INGESTION_PROHIBITED", f"{req.transport} streaming is not connected; import a "
                                                            "file (FILE_IMPORT) instead")
        t = p.tenant_id
        c = self._import_guard(p, project_id, req.cohort_id, req.data_origin, req.provenance.source_file_sha256,
                               "TELEMETRY", req.received_at)
        units = {u["serial"]: u for u in c.request["units"]}
        seen_ids, seen_keys = set(), set()
        for b in self._batches(t, c.cohort_id, "TELEMETRY"):
            if b.status == "REFUSED":
                continue
            for o in b.records:
                if o["status"] == "ACCEPTED":
                    seen_ids.add(o["observation_id"])
                    seen_keys.add((o["serial"], o["sensor_id"], engine._utc_key(engine._dt(o["timestamp"]))))
        records = engine.check_telemetry([o.model_dump() for o in req.observations], units, req.received_at,
                                         seen_ids, seen_keys)
        ok = [r for r in records if r["status"] == "ACCEPTED"]
        n0 = self._telemetry_gate(p, c, req, ok) if ok else None
        passed = bool(n0 and n0["decision"] == "PASS")
        counts: dict[str, int] = {}
        for r in records:
            for code in r["codes"]:
                counts[code] = counts.get(code, 0) + 1
        b = N8ImportBatch(batch_id=new_id("N8B"), tenant_id=t, project_id=project_id, cohort_id=c.cohort_id,
                          kind="TELEMETRY", batch_ref=req.batch_ref, data_origin=req.data_origin,
                          source_file_sha256=req.provenance.source_file_sha256, received_at=req.received_at,
                          records=records, accepted=len(ok) if passed else 0,
                          rejected=len(records) - (len(ok) if passed else 0), rejection_counts=counts, n0=n0,
                          status=("ACCEPTED" if len(ok) == len(records) else "PARTIALLY_ACCEPTED") if passed
                          else "REFUSED", imported_by=p.principal_id, imported_at=self.clock())
        self._store_batch(p, c, b)
        return b

    def _telemetry_gate(self, p: Principal, c: N8Cohort, req: TelemetryBatch, ok: list[dict]) -> dict:
        synthetic = c.data_origin == "SYNTHETIC"
        payload = {"batch_id": req.batch_ref, "project_id": c.project_id, "cohort_ref": c.cohort_id,
                   "data_origin": c.data_origin, "transport": req.transport,
                   "provenance": req.provenance.model_dump(mode="json"),
                   "received_at": req.received_at.isoformat(), "cohort_serials": [u["serial"] for u in c.request["units"]],
                   "observations": [{k: o[k] for k in ("observation_id", "serial", "sensor_id", "quantity", "value",
                                                       "unit", "timestamp")} for o in ok],
                   "data_label": c.data_label}
        aid = f"TEL-{c.cohort_id}-{req.batch_ref}"
        sha = sha256_hex(canonical_json(payload))
        art = Artifact(tenant_id=p.tenant_id, project_id=c.project_id, artifact_id=aid, artifact_type="TELEMETRY_BATCH",
                       source_id=c.request["source_id"], processing_purpose="LIFECYCLE",
                       release_stage="CONCEPT" if synthetic else "PILOT", revision="A", synthetic=synthetic,
                       source_sha256=sha, payload=payload, source_artifact_ids=[c.bom_ref])
        res = self.pipeline.evaluate(self._svc(p), EvaluateRequest(artifact=art, origin_node="N8"))
        d = res.decision
        return {"artifact": f"{aid}@{res.canonical_artifact.revision if res.canonical_artifact else 'A'}",
                "decision": d.decision, "decision_id": d.decision_id,
                "violated_codes": sorted({v.code for v in d.violated_rules}), "explanation": d.explanation[:500]}

    def import_warranty(self, p: Principal, project_id: str, req: WarrantyBatch) -> N8ImportBatch:
        t = p.tenant_id
        c = self._import_guard(p, project_id, req.cohort_id, req.data_origin, req.source.source_file_sha256,
                               "WARRANTY", req.received_at)
        units = {u["serial"]: u for u in c.request["units"]}
        earlier = [r for b in self._batches(t, c.cohort_id, "WARRANTY") for r in b.records if r["status"] == "ACCEPTED"]
        records = engine.check_warranty([x.model_dump() for x in req.cases], units, c.data_origin,
                                        c.request["currency"], earlier)
        counts: dict[str, int] = {}
        for r in records:
            for code in r["codes"]:
                counts[code] = counts.get(code, 0) + 1
        ok = sum(1 for r in records if r["status"] == "ACCEPTED")
        b = N8ImportBatch(batch_id=new_id("N8B"), tenant_id=t, project_id=project_id, cohort_id=c.cohort_id,
                          kind="WARRANTY", batch_ref=req.batch_ref, data_origin=req.data_origin,
                          source_file_sha256=req.source.source_file_sha256, received_at=req.received_at,
                          records=records, accepted=ok, rejected=len(records) - ok, rejection_counts=counts, n0=None,
                          status="ACCEPTED" if ok == len(records) else ("PARTIALLY_ACCEPTED" if ok else "REFUSED"),
                          imported_by=p.principal_id, imported_at=self.clock())
        self._store_batch(p, c, b)
        return b

    # ==========================================================================================
    # N8.4 / N8.5 analyze
    # ==========================================================================================
    def _test_links(self, tenant: str, c: N8Cohort) -> dict[str, dict]:
        out: dict[str, dict] = {}
        refs = {f"{t['artifact_id']}@{t['revision']}" for u in c.request["units"] for t in u.get("test_refs") or []}
        with self.db.session() as s:
            repo = Repository(s)
            for ref in sorted(refs):
                aid, rev = _split(ref)
                row = repo.get_artifact(tenant, aid, rev)
                d = repo.latest_decision(tenant, aid, rev) if row else None
                if row is None or row.artifact_type != "VERIFICATION_RELEASE" or d is None or d.decision != "PASS":
                    out[ref] = {"ok": False, "reason": "not an N0 PASS VERIFICATION_RELEASE"}
                    continue
                top = repo.latest_revision(tenant, aid)
                pl = row.canonical.get("payload") or {}
                released = any(m.status == "RELEASED" and "N8" in m.target_nodes for m in repo.releases(tenant, aid, rev))
                if top is not None and top.revision_order > row.revision_order:
                    out[ref] = {"ok": False, "reason": f"superseded by @{top.revision}"}
                elif not released or pl.get("target") != "N8":
                    out[ref] = {"ok": False, "reason": "not released to N8 by an N0 manifest"}
                elif pl.get("design_revision") != c.bom_design_revision:
                    out[ref] = {"ok": False, "reason": f"verified design revision {pl.get('design_revision')} ≠ "
                                                       f"BOM {c.bom_design_revision}"}
                elif pl.get("verification_status") != "VERIFIED":
                    out[ref] = {"ok": False, "reason": "verification status is not VERIFIED"}
                elif row.synthetic and c.data_origin == "PRODUCTION":
                    out[ref] = {"ok": False, "reason": "synthetic verification cannot support production units"}
                else:
                    out[ref] = {"ok": True, "reason": "linked", "unit_serials": pl.get("unit_serials") or [],
                                "design_revision": pl.get("design_revision")}
        return out

    def _n7_context(self, tenant: str, project_id: str) -> dict:
        fin = getattr(self.state, "n7f", None)
        none = {"status": "NONE", "warranty_allowance": None, "allowance_ref": None, "currency": None,
                "assessment_sha256": None, "illustrative": True}
        if fin is None:
            return none
        rows = fin._assessments(tenant, project_id)
        if not rows:
            return none
        cur = fin.current_dossier(tenant, project_id)
        if cur and cur["status"] == "LIVE":
            a = next(x for x in rows if x.assessment_id == cur["assessment_id"])
            status, ref = "N7_REVIEWED", f"{cur['artifact_id']}@{cur['revision']}"
        else:
            a, status, ref = rows[-1], "N7_UNREVIEWED", f"n7_assessment:{rows[-1].assessment_id}"
        items = [i for i in a.cost.get("allowance_items") or [] if i.get("category") == "WARRANTY_ALLOWANCE"]
        allowance = sum((Decimal(str(i["amount"])) for i in items), Decimal(0)) if items else None
        return {"status": status, "warranty_allowance": None if allowance is None else str(allowance),
                "allowance_ref": ref, "currency": a.cost.get("currency"), "assessment_sha256": a.assessment_sha256,
                "illustrative": True}

    def _inputs(self, tenant: str, c: N8Cohort) -> dict:
        _, bom = self._artifact_payload(tenant, c.bom_ref, "BOM_RELEASE")
        aid, rev = _split(c.bom_ref)
        with self.db.session() as s:
            top = Repository(s).latest_revision(tenant, aid)
        sourcing = self._artifact_payload(tenant, c.sourcing_ref, "SOURCING_HANDOFF")[1] if c.sourcing_ref else None
        n5 = getattr(self.state, "n5", None)
        suppliers = {k: v.status for k, v in n5.suppliers(tenant).items()} if n5 else {}
        src = self._source(tenant, c.request["source_id"])
        return {"bom": bom, "bom_current": top is None or top.revision == rev, "sourcing": sourcing,
                "suppliers": suppliers, "source_ok": bool(src and src.approval_status == "APPROVED"),
                "test_links": self._test_links(tenant, c), "n7": self._n7_context(tenant, c.project_id),
                "telemetry": [dump(b) for b in self._batches(tenant, c.cohort_id, "TELEMETRY")],
                "warranty": [dump(b) for b in self._batches(tenant, c.cohort_id, "WARRANTY")]}

    def analyze(self, p: Principal, project_id: str, req: AnalyzeRequest) -> N8Assessment:
        t = p.tenant_id
        c = self._cohort(t, project_id, req.cohort_id)
        x = self._inputs(t, c)
        cohort = {**c.request, "bom_ref": c.bom_ref, "sourcing_ref": c.sourcing_ref}
        res = engine.analyze(cohort, x["bom"], x["sourcing"], x["test_links"], x["suppliers"], x["bom_current"],
                             x["source_ok"], x["telemetry"], x["warranty"], x["n7"], self.clock())
        a = N8Assessment(
            assessment_id=new_id("N8A"), tenant_id=t, project_id=project_id, cohort_id=c.cohort_id,
            pinned={"cohort_sha256": c.cohort_sha256, "bom_ref": c.bom_ref, "sourcing_ref": c.sourcing_ref,
                    "source_id": c.request["source_id"], "feedback_source_id": c.request["feedback_source_id"],
                    "telemetry_batches": [b["batch_id"] for b in x["telemetry"]],
                    "warranty_batches": [b["batch_id"] for b in x["warranty"]],
                    "n7": {k: x["n7"][k] for k in ("status", "allowance_ref", "assessment_sha256")},
                    "test_links": {k: v["ok"] for k, v in x["test_links"].items()}},
            state=res["state"], genealogy=res["genealogy"], telemetry=res["telemetry"], warranty=res["warranty"],
            cohort_analysis=res["cohort_analysis"], n7_context=res["n7_context"], findings=res["findings"],
            proposals=res["proposals"], data_origin=c.data_origin, data_label=c.data_label,
            engine_version=engine.ENGINE_VERSION, created_by=p.principal_id, created_at=self.clock())
        a = a.model_copy(update={"assessment_sha256": _hash(a, "assessment_sha256")})
        superseded = self._assessments(t, project_id)
        with self.db.session() as s:
            s.add(N8AssessmentRow(assessment_id=a.assessment_id, tenant_id=t, project_id=project_id,
                                  cohort_id=c.cohort_id, assessment_sha256=a.assessment_sha256, state=a.state,
                                  record=dump(a)))
            Repository(s).add_edge(t, f"n8_cohort:{c.cohort_id}", f"n8_assessment:{a.assessment_id}", "ASSESSED_IN",
                                   node="N8")
            self._event(s, t, project_id, f"assessment:{a.assessment_id}", a.state, p.principal_id,
                        assessment_sha256=a.assessment_sha256)
            for old in superseded:
                self._event(s, t, project_id, f"assessment:{old.assessment_id}", "SUPERSEDED", p.principal_id,
                            reason=f"superseded by {a.assessment_id}")
            self._audit(s, p, "N8_LIFECYCLE_ANALYZED", f"n8_assessment:{a.assessment_id}",
                        {"cohort_id": c.cohort_id, "state": a.state, "assessment_sha256": a.assessment_sha256,
                         "codes": sorted({f.code for f in a.findings if f.outcome != "INFO"})})
        return a

    def stale_reasons(self, tenant: str, a: N8Assessment, latest_id: Optional[str] = None) -> list[str]:
        reasons = []
        latest_id = latest_id or self._latest(tenant, a.project_id).assessment_id
        if latest_id != a.assessment_id:
            reasons.append(f"superseded by assessment {latest_id}")
        tel = [b.batch_id for b in self._batches(tenant, a.cohort_id, "TELEMETRY")]
        war = [b.batch_id for b in self._batches(tenant, a.cohort_id, "WARRANTY")]
        if tel != a.pinned["telemetry_batches"] or war != a.pinned["warranty_batches"]:
            reasons.append("new telemetry / warranty data imported since the assessment")
        aid, rev = _split(a.pinned["bom_ref"])
        with self.db.session() as s:
            top = Repository(s).latest_revision(tenant, aid)
        if top is not None and top.revision != rev:
            reasons.append(f"N3 BOM revised: {aid} is now @{top.revision}")
        n7 = self._n7_context(tenant, a.project_id)
        if (n7["allowance_ref"], n7["assessment_sha256"]) != (a.pinned["n7"]["allowance_ref"],
                                                              a.pinned["n7"]["assessment_sha256"]):
            reasons.append("N7 financial context changed")
        src = self._source(tenant, a.pinned["source_id"])
        if src is None or src.approval_status != "APPROVED":
            reasons.append(f"N0 source {a.pinned['source_id']} is no longer APPROVED")
        return reasons

    def _verify(self, a: N8Assessment) -> None:
        if _hash(a.model_copy(update={"assessment_sha256": None}), "assessment_sha256") != a.assessment_sha256:
            raise N0Error(409, "ASSESSMENT_TAMPERED", f"stored assessment {a.assessment_id} does not match its hash")

    def assessment(self, tenant: str, project_id: str) -> dict:
        a = self._latest(tenant, project_id)
        reasons = self.stale_reasons(tenant, a, a.assessment_id)
        reviews = self._reviews(tenant, a.assessment_id)
        return {"assessment": dump(a), "live_status": "STALE" if reasons else "CURRENT", "stale_reasons": reasons,
                "review": dump(reviews[-1]) if reviews else None,
                "feedback": [dump(x) for x in self._feedback(tenant, a.assessment_id)]}

    # ==========================================================================================
    # N8.6 human feedback, review and proposal-only release
    # ==========================================================================================
    def _evidence(self, tenant: str, a: N8Assessment) -> set[str]:
        c = self._cohort(tenant, a.project_id, a.cohort_id)
        return engine.evidence_index({**c.request, "bom_ref": c.bom_ref, "sourcing_ref": c.sourcing_ref},
                                     [dump(b) for b in self._batches(tenant, c.cohort_id, "TELEMETRY")],
                                     [dump(b) for b in self._batches(tenant, c.cohort_id, "WARRANTY")], dump(a))

    def feedback(self, p: Principal, project_id: str, req: N8Feedback) -> N8FeedbackRecord:
        t = p.tenant_id
        rows = self._assessments(t, project_id)
        a = next((x for x in rows if x.assessment_sha256 == req.assessment_sha256), None)
        if a is None:
            raise N0Error(404, "ASSESSMENT_NOT_FOUND", "no assessment of this project has that SHA-256")
        if a.assessment_id != rows[-1].assessment_id:
            raise N0Error(409, "STALE_ASSESSMENT", f"feedback must reference the current assessment "
                                                   f"{rows[-1].assessment_id}")
        if self._reviews(t, a.assessment_id):
            raise N0Error(409, "ASSESSMENT_ALREADY_REVIEWED", "this assessment is reviewed; re-analyze first")
        index = self._evidence(t, a)
        resolution = {r: r in index for r in req.evidence_refs}
        rec = N8FeedbackRecord(**req.model_dump(), feedback_id=new_id("N8F"), tenant_id=t, project_id=project_id,
                               assessment_id=a.assessment_id, author=p.principal_id, evidence_resolution=resolution,
                               status="VALIDATED_PENDING_REVIEW" if all(resolution.values())
                               else "REJECTED_EVIDENCE_UNRESOLVED", recorded_at=self.clock())
        with self.db.session() as s:
            s.add(N8HumanFeedbackRow(feedback_id=rec.feedback_id, tenant_id=t, project_id=project_id,
                                     assessment_id=a.assessment_id, record=dump(rec)))
            self._event(s, t, project_id, f"assessment:{a.assessment_id}", f"FEEDBACK_{rec.status}", p.principal_id,
                        feedback_id=rec.feedback_id, target=req.target_node)
            self._audit(s, p, "N8_FEEDBACK_RECORDED", f"n8_assessment:{a.assessment_id}",
                        {"feedback_id": rec.feedback_id, "kind": req.kind, "status": rec.status})
        return rec

    def _preparers(self, tenant: str, a: N8Assessment) -> list[str]:
        c = self._cohort(tenant, a.project_id, a.cohort_id)
        who = {c.created_by, a.created_by} | {b.imported_by for b in self._batches(tenant, a.cohort_id)}
        who |= {f.author for f in self._feedback(tenant, a.assessment_id)}
        return sorted(who)

    def _all_proposals(self, tenant: str, a: N8Assessment) -> list[dict]:
        out = list(a.proposals)
        for fb in self._feedback(tenant, a.assessment_id):
            if fb.status != "VALIDATED_PENDING_REVIEW" or fb.kind not in FEEDBACK_KIND:
                continue
            out.append({"proposal_id": f"HF-{fb.feedback_id}", "target_node": fb.target_node,
                        "kind": FEEDBACK_KIND[fb.kind], "title": fb.title, "rationale": fb.description[:1500],
                        "evidence_refs": fb.evidence_refs, "action": "PROPOSE", "origin": "HUMAN_FEEDBACK"})
        return out

    def review(self, p: Principal, project_id: str, req: N8Review) -> N8ReviewRecord:
        t = p.tenant_id
        rows = self._assessments(t, project_id)
        if not rows:
            raise N0Error(404, "NO_ASSESSMENT", f"project {project_id} has no N8 lifecycle assessment")
        a = rows[-1]
        if req.assessment_sha256 != a.assessment_sha256:
            if any(x.assessment_sha256 == req.assessment_sha256 for x in rows[:-1]):
                raise N0Error(409, "STALE_REVIEW", f"that assessment is superseded by {a.assessment_id}")
            raise N0Error(409, "ASSESSMENT_HASH_MISMATCH", "the review must quote the current assessment's SHA-256")
        self._verify(a)
        if self._reviews(t, a.assessment_id):
            raise N0Error(409, "DUPLICATE_REVIEW", f"assessment {a.assessment_id} has already been reviewed")
        reasons = self.stale_reasons(t, a, a.assessment_id)
        if reasons:
            raise N0Error(409, "STALE_REVIEW", "; ".join(reasons))
        if p.principal_id in self._preparers(t, a):
            raise N0Error(403, "SEPARATION_OF_DUTIES", "the lifecycle reviewer cannot be the cohort author, an "
                                                       "importer, the analyst or a feedback author")
        if req.decision == "APPROVED":
            if a.state == "BLOCK":
                raise N0Error(409, "BLOCK_NOT_APPROVABLE", "a BLOCK lifecycle assessment can never be approved")
            if a.state == "REWORK":
                raise N0Error(409, "REWORK_OPEN", "resolve the REWORK findings and re-analyze first")
        review_id = new_id("N8V")
        with self.db.session() as s:
            ev = Repository(s).append_approval(
                tenant_id=t, artifact_id=f"n8-assessment:{a.assessment_id}", exact_revision=a.assessment_sha256[:32],
                approver_id=p.principal_id, approver_role=REVIEWER_ROLE, decision=req.decision,
                scope="EVIDENCE_ATTESTATION", reason=f"{req.reason[:400]} | assessment {a.assessment_sha256[:16]}")
        packages = self._release_all(p, a, review_id) if req.decision == "APPROVED" else []
        rv = N8ReviewRecord(**req.model_dump(), review_id=review_id, tenant_id=t, project_id=project_id,
                            assessment_id=a.assessment_id, reviewer=p.principal_id, approval_event_id=ev.approval_id,
                            packages=packages, reviewed_at=self.clock())
        with self.db.session() as s:
            s.add(N8ReviewRow(review_id=review_id, tenant_id=t, project_id=project_id, assessment_id=a.assessment_id,
                              record=dump(rv)))
            Repository(s).add_edge(t, f"approval:{ev.approval_id}", f"n8_assessment:{a.assessment_id}",
                                   "APPROVES" if req.decision == "APPROVED" else "REJECTS", scope="N8_LIFECYCLE_REVIEW")
            self._event(s, t, project_id, f"assessment:{a.assessment_id}", f"REVIEW_{req.decision}", p.principal_id,
                        review_id=review_id, packages=[{"target": x["target"], "status": x["status"]} for x in packages])
            self._audit(s, p, f"N8_LIFECYCLE_REVIEW_{req.decision}", f"n8_assessment:{a.assessment_id}",
                        {"review_id": review_id, "approval_id": ev.approval_id,
                         "packages": [{"target": x["target"], "status": x["status"], "codes": x["violated_codes"]}
                                      for x in packages]})
        return rv

    def _release_all(self, p: Principal, a: N8Assessment, review_id: str) -> list[dict]:
        t = p.tenant_id
        props = self._all_proposals(t, a)
        targets = sorted({x["target_node"] for x in props})
        prepared = self._preparers(t, a)
        cases = [{k: c[k] for k in ("case_id", "serial", "diagnostic_status", "service_cost")}
                 for c in a.warranty["cases"]]
        synthetic = a.data_origin == "SYNTHETIC"
        n7 = a.n7_context
        allowance_ok = n7.get("cost_to_allowance_pct") is not None
        out = []
        for target in targets:
            payload = {
                "feedback_id": "LCF-" + sha256_hex(canonical_json({"a": a.assessment_id, "t": target}))[:24],
                "target": target, "project_id": a.project_id, "cohort_ref": a.cohort_id, "bom_ref": a.pinned["bom_ref"],
                "assessment_id": a.assessment_id, "assessment_sha256": a.assessment_sha256, "review_id": review_id,
                "approved_by": p.principal_id, "prepared_by": prepared, "state": a.state,
                "data_origin": a.data_origin,
                "evidence_class": "SYNTHETIC_DEMONSTRATION" if synthetic else "PRODUCTION_EVIDENCE",
                "data_label": a.data_label, "proposal_only": True, "auto_apply": False,
                "engineering_qualification": "NOT_ASSESSED", "proposal_scope": PROPOSAL_ONLY_LABEL,
                "population": a.genealogy["population"], "cases": cases,
                "affected_units": unique_affected_units(cases),
                "observed_proportion_pct": a.warranty["observed_proportion_pct"],
                "service_cost_total": a.warranty["service_cost_total"],
                "currency": a.n7_context.get("currency") or self._cohort(t, a.project_id, a.cohort_id).request["currency"],
                "warranty_allowance": n7.get("warranty_allowance") if allowance_ok else None,
                "allowance_ref": n7.get("allowance_ref") if allowance_ok else None,
                "cost_to_allowance_pct": n7.get("cost_to_allowance_pct") if allowance_ok else None,
                "proposals": [{k: x[k] for k in ("proposal_id", "target_node", "kind", "title", "rationale",
                                                 "evidence_refs", "action")} for x in props if x["target_node"] == target]}
            out.append(self._release_one(p, a, target, payload))
        return out

    def _release_one(self, p: Principal, a: N8Assessment, target: str, payload: dict) -> dict:
        t = p.tenant_id
        aid = f"LCF-{a.project_id}-{target}"
        sha = sha256_hex(canonical_json(payload))
        with self.db.session() as s:
            top = Repository(s).latest_revision(t, aid)
            rev = _next_revision(top.revision if top else None, top.payload_sha256 if top else None, sha)
        synthetic = a.data_origin == "SYNTHETIC"
        art = Artifact(tenant_id=t, project_id=a.project_id, artifact_id=aid, artifact_type="LIFECYCLE_FEEDBACK",
                       source_id=a.pinned["feedback_source_id"], processing_purpose="CLOSED_LOOP_FEEDBACK",
                       release_stage="CONCEPT" if synthetic else "PILOT", revision=rev, synthetic=synthetic,
                       source_sha256=sha, payload=payload, source_artifact_ids=[a.pinned["bom_ref"]])
        res = self.pipeline.evaluate(self._svc(p), EvaluateRequest(artifact=art, origin_node="N8",
                                                                   requested_destinations=[target]))
        d = res.decision
        rev = res.canonical_artifact.revision if res.canonical_artifact else rev
        pkg = {"package_id": new_id("N8P"), "target": target, "artifact_id": aid, "revision": rev,
               "n0_decision": d.decision, "violated_codes": sorted({v.code for v in d.violated_rules}),
               "payload_sha256": sha, "proposals": len(payload["proposals"]), "manifest_id": None,
               "proposal_only": True, "applied_upstream": False}
        if d.decision != "PASS":
            pkg.update(status="REFUSED", reason=f"N0 decision {d.decision}: {d.explanation}"[:1000])
        else:
            try:
                with self.db.session() as s:
                    repo = Repository(s)
                    ap = record_approval(repo, p, ApprovalRequest(
                        artifact_id=aid, exact_revision=rev, scope="RELEASE", decision="APPROVED",
                        reason=f"N8 proposal-only lifecycle feedback to {target} ({a.assessment_sha256[:16]})"),
                        self.clock(), self.store)
                    m = release_handoff(repo, p, HandoffReleaseRequest(
                        artifact_id=aid, revision=rev, source_node="N8", target_nodes=[target],
                        approval_id=ap.approval_event.approval_id), self.clock())
                pkg.update(status="RELEASED", manifest_id=m.manifest_id,
                           reason=f"proposal-only feedback released to {target} via N0 manifest {m.manifest_id}")
            except N0Error as err:
                pkg.update(status="REFUSED", reason=f"{err.code}: {err.message}"[:1000])
        with self.db.session() as s:
            s.add(N8FeedbackPackageRow(package_id=pkg["package_id"], tenant_id=t, project_id=a.project_id,
                                       assessment_id=a.assessment_id, target=target, status=pkg["status"],
                                       record={**pkg, "payload": payload}))
            if pkg["status"] == "RELEASED":
                Repository(s).add_edge(t, f"n8_assessment:{a.assessment_id}", f"artifact:{aid}@{rev}",
                                       "PROPOSED_TO", node=target)
        return pkg

    # ==========================================================================================
    # views
    # ==========================================================================================
    def handoff(self, tenant: str, project_id: str) -> dict:
        rows = self._assessments(tenant, project_id)
        latest = rows[-1].assessment_id if rows else None
        with self.db.session() as s:
            pkgs = [r.record for r in s.scalars(select(N8FeedbackPackageRow).where(
                N8FeedbackPackageRow.tenant_id == tenant, N8FeedbackPackageRow.project_id == project_id)
                .order_by(N8FeedbackPackageRow.created_at))]
        current: dict[str, dict] = {}
        for pk in pkgs:
            if pk["status"] == "RELEASED":
                current[pk["target"]] = pk
        by_assessment = {x.assessment_id: x for x in rows}
        out = {}
        for target, pk in sorted(current.items()):
            a = by_assessment.get(pk["payload"]["assessment_id"])
            reasons = self.stale_reasons(tenant, a, latest) if a else ["assessment missing"]
            out[target] = {"artifact": f"{pk['artifact_id']}@{pk['revision']}", "manifest_id": pk["manifest_id"],
                           "assessment_id": pk["payload"]["assessment_id"], "proposals": pk["payload"]["proposals"],
                           "status": "STALE" if reasons else "LIVE", "stale_reasons": reasons,
                           "proposal_only": True, "applied_upstream": False,
                           "evidence_class": pk["payload"]["evidence_class"]}
        return {"schema_version": "N8Handoff.v1", "project_id": project_id, "proposal_only": True,
                "proposal_scope": PROPOSAL_ONLY_LABEL, "targets": out,
                "history": [{"target": pk["target"], "artifact": f"{pk['artifact_id']}@{pk['revision']}",
                             "status": pk["status"], "n0_decision": pk["n0_decision"],
                             "violated_codes": pk["violated_codes"], "assessment_id": pk["payload"]["assessment_id"]}
                            for pk in pkgs],
                "upstream_mutations": "none: N2 / N3 / N4 / N5 / N7 decide on proposals in their own change control"}

    def report(self, tenant: str, project_id: str) -> dict:
        a = self._latest(tenant, project_id)
        reasons = self.stale_reasons(tenant, a, a.assessment_id)
        with self.db.session() as s:
            ai = [r.record for r in s.scalars(select(N8AiValidationRow).where(
                N8AiValidationRow.tenant_id == tenant, N8AiValidationRow.project_id == project_id)
                .order_by(N8AiValidationRow.created_at))]
        return {"schema_version": "N8LifecycleReport.v1", "title": "N8 Internal Lifecycle Report",
                "n8_version": N8_VERSION, "engine_version": engine.ENGINE_VERSION, "project_id": project_id,
                "data_origin": a.data_origin, "data_label": a.data_label,
                "evidence_class": "SYNTHETIC_DEMONSTRATION" if a.data_origin == "SYNTHETIC" else "PRODUCTION_EVIDENCE",
                "engineering_qualification": "NOT_ASSESSED", "gateway_note": GATEWAY_NOTE,
                "proposal_scope": PROPOSAL_ONLY_LABEL, "assessment": dump(a),
                "live_status": "STALE" if reasons else "CURRENT", "stale_reasons": reasons,
                "reviews": [dump(r) for r in self._reviews(tenant, a.assessment_id)],
                "feedback": [dump(x) for x in self._feedback(tenant, a.assessment_id)],
                "handoff": self.handoff(tenant, project_id), "ai_validations": ai,
                "training_readiness": self.training_readiness(tenant, project_id),
                "audit_trail": self._events(tenant, project_id),
                "not_included": ["live MQTT / OPC UA / MES ingestion", "live AI inference", "RUL / reliability models",
                                 "field reliability validation", "engineering qualification",
                                 "automatic upstream changes"]}

    # ==========================================================================================
    # AI boundary and training readiness
    # ==========================================================================================
    def validate_ai(self, p: Principal, project_id: str, req: UntrustedProposalBatch) -> dict:
        t = p.tenant_id
        rows = self._assessments(t, project_id)
        if not rows:
            raise N0Error(404, "NO_ASSESSMENT", "validate AI hypotheses against an analyzed cohort")
        report = ai_guard.validate(req, self._evidence(t, rows[-1]), rows[-1].assessment_sha256)
        report.update(validation_id=new_id("N8AI"), project_id=project_id, assessment_id=rows[-1].assessment_id,
                      validated_by=p.principal_id, validated_at=self.clock().isoformat())
        with self.db.session() as s:
            s.add(N8AiValidationRow(validation_id=report["validation_id"], tenant_id=t, project_id=project_id,
                                    record=report))
            self._event(s, t, project_id, f"ai_batch:{req.batch_id}", "AI_BATCH_VALIDATED", p.principal_id,
                        **report["summary"])
            self._audit(s, p, "N8_AI_BATCH_VALIDATED", f"n8_ai:{report['validation_id']}",
                        {"batch_id": req.batch_id, **report["summary"], "routed": False})
        return report

    def training_readiness(self, tenant: str, project_id: str) -> dict:
        st = self.settings
        prod_units, prod_readings, tel_units, synthetic_records = set(), 0, set(), 0
        per_label: dict[str, set[str]] = {}
        training_grant = []
        for c in self._cohorts(tenant, project_id):
            batches = self._batches(tenant, c.cohort_id)
            if c.data_origin == "SYNTHETIC":
                synthetic_records += sum(len(b.records) for b in batches) + c.population
                continue
            src = self._source(tenant, c.request["source_id"])
            training_grant.append(bool(src and "MODEL_TRAINING" in src.permitted_use))
            prod_units |= {u["serial"] for u in c.request["units"]}
            for b in batches:
                if b.status == "REFUSED":
                    continue
                for r in b.records:
                    if r["status"] != "ACCEPTED":
                        continue
                    if b.kind == "TELEMETRY":
                        prod_readings += 1
                        tel_units.add(r["serial"])
                    elif r["diagnostic_status"] == "CONFIRMED":
                        per_label.setdefault(r["failure_label"], set()).add(r["serial"])
        labels_ok = sorted(k for k, v in per_label.items() if len(v) >= st.min_confirmed_failures_per_label)
        checks = [
            {"criterion": "distinct production units", "required": st.min_production_units, "actual": len(prod_units)},
            {"criterion": "production units with telemetry", "required": st.min_units_with_telemetry,
             "actual": len(tel_units)},
            {"criterion": "accepted production readings", "required": st.min_production_readings,
             "actual": prod_readings},
            {"criterion": f"failure labels with ≥ {st.min_confirmed_failures_per_label} CONFIRMED affected units",
             "required": st.min_failure_labels, "actual": len(labels_ok)},
            {"criterion": "every production source grants MODEL_TRAINING", "required": True,
             "actual": bool(training_grant) and all(training_grant)},
        ]
        for c in checks:
            c["met"] = c["actual"] >= c["required"] if not isinstance(c["required"], bool) else c["actual"] is True
        ready = all(c["met"] for c in checks)
        return {"project_id": project_id, "status": "READY_FOR_DATASET_CURATION" if ready else "NOT_READY",
                "checks": checks, "confirmed_affected_units_by_label": {k: len(v) for k, v in sorted(per_label.items())},
                "synthetic_records_excluded": synthetic_records,
                "models": {"rul": "NOT_TRAINED (out of scope)", "anomaly_ml": "NOT_TRAINED (out of scope)",
                           "live_inference": "NOT_CONNECTED"},
                "note": "Readiness of the data for dataset curation only. Synthetic records never count; no model is "
                        "trained or calibrated by N8."}


__all__ = ["LifecycleService", "AnalyzeRequest", "REVIEWER_ROLE"]
