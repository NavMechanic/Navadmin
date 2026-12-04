"""N6 v2 tender execution service (append-only): intake → amendments → compliance evidence → tender section
of the N6 assessment → pricing sensitivity → independent internal review → SHA-256-linked bid package.

    intake       a SYNTHETIC tender from an N0 source whose data_origin is SYNTHETIC (no portal connection),
                 priced on existing N6 terms; clause upstream refs (N2 PRD requirements, N3–N5 artifacts) and
                 the optional N1 opportunity must resolve to N0 PASS artifacts.
    amendments   gap-free, numbered corrigenda bound to the exact current revision hash.
    evidence     claims / document status (commercial_operator) and owner verification (the clause's
                 ``reviewer_owner``, never the claimant), each bound to the current revision hash.
    assessment   ``CommercialService.assess`` embeds ``evaluate`` (N6.1–N6.5) and seals the record by SHA-256.
    sensitivity  scenario comparisons on the locked assessment; terms and assessment are never modified.
    review       a ``commercial_approver`` who prepared nothing quotes the assessment hash and the tender
                 revision hash; approval packages an N0-checked COMMERCIAL_PROPOSAL that is routed to no node.

Nothing here connects to GeM / CPPP or any portal, verifies official eligibility, signs, submits, buys or
banks: every tender, declaration, evidence item and approval is synthetic.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import DateTime, Index, Integer, String, event, select
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import DDL

from ..db import Base, JSONType, append_only_ddl
from ..errors import N0Error
from ..governance import record_approval
from ..models import (NONBINDING_PROPOSAL_LABEL, SYNTHETIC_TENDER_LABEL, ApprovalRequest, Artifact, EvaluateRequest,
                      utcnow)
from ..n5.service import _next_revision
from ..repository import Repository, dump, new_id
from ..rules import canonical_json, normalize_revision, sha256_hex
from ..security import Principal
from . import tender_engine as te
from .tender_models import (NO_PORTAL_NOTE, AmendmentEntry, EvidenceSubmission, N6TenderReview, N6TenderReviewRecord,
                            PriceSensitivityRequest, TenderIntake, TenderRevisionRecord)

APPROVER_ROLE = "commercial_approver"
OPPORTUNITY_TYPES = ("COMMERCIAL_SHORTLIST", "RFQ", "MARKET_BATCH", "BUYER_RECORD")


class _Rec:
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    record: Mapped[dict] = mapped_column(JSONType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class N6TenderRevisionRow(_Rec, Base):
    __tablename__ = "n6_tender_revisions"
    tender_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant: Mapped[str] = mapped_column(String(128), primary_key=True)
    revision_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (Index("ix_n6_tender_project", "tenant_id", "project_id"),)


class N6TenderEvidenceRow(_Rec, Base):
    __tablename__ = "n6_tender_evidence"
    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tender_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)


class N6SensitivityRunRow(_Rec, Base):
    __tablename__ = "n6_sensitivity_runs"
    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class N6TenderReviewRow(_Rec, Base):
    __tablename__ = "n6_tender_reviews"
    review_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class N6BidPackageRow(_Rec, Base):
    __tablename__ = "n6_bid_packages"
    package_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class N6TenderEventRow(_Rec, Base):
    __tablename__ = "n6_tender_events"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)


N6_TENDER_TABLES = ("n6_bid_packages", "n6_sensitivity_runs", "n6_tender_events", "n6_tender_evidence",
                    "n6_tender_reviews", "n6_tender_revisions")
for _name in N6_TENDER_TABLES:
    for _dialect in ("postgresql", "sqlite"):
        for _stmt in append_only_ddl(_name, _dialect):
            event.listen(Base.metadata.tables[_name], "after_create", DDL(_stmt).execute_if(dialect=_dialect))


def _split(ref: str) -> tuple[str, str]:
    aid, _, rev = ref.partition("@")
    return aid, normalize_revision(rev) or rev


class TenderService:
    def __init__(self, state) -> None:
        self.state, self.db, self.store, self.clock = state, state.db, state.store, state.clock
        self.pipeline = state.pipeline

    # ==========================================================================================
    # helpers
    # ==========================================================================================
    @staticmethod
    def _svc(p: Principal) -> Principal:
        return Principal(principal_id=f"svc-n6@{p.tenant_id}", tenant_id=p.tenant_id, roles=["node_service"],
                         assigned_roles=["service"], nodes=["N6"], clearance=p.clearance, auth_method="internal")

    def _event(self, s, tenant: str, project_id: str, status: str, actor: str, **details: Any) -> None:
        s.add(N6TenderEventRow(event_id=new_id("N6TE"), tenant_id=tenant, project_id=project_id,
                               record={"status": status, "actor": actor, "at": self.clock().isoformat(), **details}))
        s.flush()

    @staticmethod
    def _audit(s, p: Principal, event_type: str, subject: str, details: dict) -> None:
        Repository(s).append_audit(tenant_id=p.tenant_id, event_type=event_type, actor_id=p.principal_id,
                                   actor_roles=p.roles, subject=subject, details=details)

    def _artifact(self, tenant: str, ref: str) -> tuple[Any, Optional[dict]]:
        """(row, payload) of an N0 PASS artifact, or (None, None)."""
        if "@" not in ref:
            return None, None
        aid, rev = _split(ref)
        with self.db.session() as s:
            repo = Repository(s)
            row = repo.get_artifact(tenant, aid, rev)
            d = repo.latest_decision(tenant, aid, rev) if row else None
            if row is None or d is None or d.decision != "PASS":
                return None, None
            return row, (row.canonical or {}).get("payload") or {}

    def _source_ok(self, tenant: str, source_id: str) -> tuple[bool, str]:
        with self.db.session() as s:
            src = Repository(s).get_source(tenant, source_id)
        if src is None or src.approval_status != "APPROVED":
            return False, f"N0 source {source_id} is not APPROVED"
        if "COMMERCIAL" not in src.permitted_use:
            return False, f"N0 source {source_id} does not permit COMMERCIAL"
        if src.data_origin != "SYNTHETIC":
            return False, f"N0 source {source_id} is {src.data_origin}: N6 v2 accepts synthetic tenders only"
        return True, "ok"

    def _revisions(self, tenant: str, project_id: str) -> list[TenderRevisionRecord]:
        with self.db.session() as s:
            return [TenderRevisionRecord.model_validate(r.record) for r in s.scalars(
                select(N6TenderRevisionRow).where(N6TenderRevisionRow.tenant_id == tenant,
                                                  N6TenderRevisionRow.project_id == project_id)
                .order_by(N6TenderRevisionRow.revision))]

    def current(self, tenant: str, project_id: str) -> Optional[TenderRevisionRecord]:
        revs = self._revisions(tenant, project_id)
        return revs[-1] if revs else None

    def _require(self, tenant: str, project_id: str) -> TenderRevisionRecord:
        cur = self.current(tenant, project_id)
        if cur is None:
            raise N0Error(404, "NO_TENDER", f"project {project_id} has no N6 tender")
        return cur

    def _submissions(self, tenant: str, tender_id: str) -> list[dict]:
        with self.db.session() as s:
            return [r.record for r in s.scalars(
                select(N6TenderEvidenceRow).where(N6TenderEvidenceRow.tenant_id == tenant,
                                                  N6TenderEvidenceRow.tender_id == tender_id)
                .order_by(N6TenderEvidenceRow.created_at, N6TenderEvidenceRow.evidence_id))]

    def _resolver(self, tenant: str, intake: dict, documents: dict[str, str]):
        declared = {d["doc_id"] for d in intake["required_documents"]}

        def resolve(ref: str) -> tuple[bool, str]:
            if ref.startswith("DOC:"):
                doc = ref[4:]
                if doc not in declared:
                    return False, "not a declared tender document"
                status = documents.get(doc, "PENDING")
                return (True, "ok") if status == "PREPARED" else (False, f"document is {status}")
            row, _ = self._artifact(tenant, ref)
            return (True, "ok") if row is not None else (False, "not an N0 PASS artifact in this tenant")
        return resolve

    def _matrix(self, tenant: str, rev: TenderRevisionRecord) -> dict:
        subs = self._submissions(tenant, rev.tender_id)
        docs: dict[str, str] = {}
        for sub in subs:
            for d in sub["documents"]:
                docs[d["doc_id"]] = d["status"]
        return te.matrix(rev.intake, rev.clause_changed_in, subs, self._resolver(tenant, rev.intake, docs))

    # ==========================================================================================
    # N6.1 intake and amendments
    # ==========================================================================================
    def _check_upstream(self, tenant: str, intake: dict) -> None:
        if intake.get("opportunity_ref"):
            row, _ = self._artifact(tenant, intake["opportunity_ref"])
            if row is None or row.artifact_type not in OPPORTUNITY_TYPES:
                raise N0Error(409, "OPPORTUNITY_REF_INVALID", f"{intake['opportunity_ref']} is not an N0 PASS N1 "
                                                              f"opportunity ({', '.join(OPPORTUNITY_TYPES)})")
        for c in intake["clauses"]:
            ref = c.get("upstream_ref")
            if not ref:
                continue
            art, _, req = ref.partition("#")
            row, pl = self._artifact(tenant, art)
            if row is None:
                raise N0Error(422, "UPSTREAM_REF_INVALID", f"clause {c['clause_id']}: {art} is not an N0 PASS artifact")
            if req and row.artifact_type != "PRD":
                raise N0Error(422, "UPSTREAM_REF_INVALID", f"clause {c['clause_id']}: #{req} needs an N2 PRD, not "
                                                           f"{row.artifact_type}")
            if req and req not in {r.get("req_id") for r in (pl or {}).get("requirements") or []}:
                raise N0Error(422, "UPSTREAM_REF_INVALID", f"clause {c['clause_id']}: {req} is not a requirement of {art}")

    def _store_revision(self, p: Principal, project_id: str, tender_id: str, revision: int, intake: dict,
                        changed: dict, amendments: list[dict]) -> TenderRevisionRecord:
        sha = te.revision_sha(tender_id, revision, intake, changed, amendments)
        rec = TenderRevisionRecord(tenant_id=p.tenant_id, project_id=project_id, tender_id=tender_id, revision=revision,
                                   intake=intake, clause_changed_in=changed, amendments=amendments,
                                   recorded_by=p.principal_id, recorded_at=self.clock(), revision_sha256=sha)
        with self.db.session() as s:
            s.add(N6TenderRevisionRow(tender_id=tender_id, revision=revision, tenant=p.tenant_id, tenant_id=p.tenant_id,
                                      project_id=project_id, revision_sha256=sha, record=dump(rec)))
            self._event(s, p.tenant_id, project_id, "TENDER_REVISION", p.principal_id, tender_id=tender_id,
                        revision=revision, revision_sha256=sha)
            self._audit(s, p, "N6_TENDER_INTAKE" if revision == 0 else "N6_TENDER_AMENDED",
                        f"n6_tender:{tender_id}@{revision}", {"project_id": project_id, "revision_sha256": sha})
        return rec

    def intake(self, p: Principal, project_id: str, req: TenderIntake) -> TenderRevisionRecord:
        t = p.tenant_id
        ok, why = self._source_ok(t, req.source.source_id)
        if not ok:
            raise N0Error(409, "TENDER_SOURCE_INVALID", why)
        terms = self.state.n6c.terms(t, req.terms_id)
        if terms["project_id"] != project_id:
            raise N0Error(409, "PROJECT_MISMATCH", f"terms {req.terms_id} belong to {terms['project_id']}")
        if req.bid_due_at.tzinfo is None or req.bid_due_at <= self.clock():
            raise N0Error(422, "DEADLINE_IN_PAST", "bid_due_at needs a time zone and must be in the future")
        body = req.model_dump(mode="json")
        try:
            te.cross_check(body)
        except te.AmendmentError as err:
            raise N0Error(422, err.code, err.message) from err
        self._check_upstream(t, body)
        if self.current(t, project_id) is not None:
            raise N0Error(409, "TENDER_EXISTS", f"project {project_id} already has a tender; amend it instead")
        with self.db.session() as s:
            if s.scalars(select(N6TenderRevisionRow).where(N6TenderRevisionRow.tenant_id == t,
                                                           N6TenderRevisionRow.tender_id == req.tender_id)).first():
                raise N0Error(409, "DUPLICATE_TENDER", f"tender {req.tender_id} already exists")
        return self._store_revision(p, project_id, req.tender_id, 0, body, {}, [])

    def amend(self, p: Principal, project_id: str, req: AmendmentEntry) -> TenderRevisionRecord:
        t = p.tenant_id
        cur = self._require(t, project_id)
        ok, why = self._source_ok(t, cur.intake["source"]["source_id"])
        if not ok:
            raise N0Error(409, "TENDER_SOURCE_INVALID", why)
        am = req.model_dump(mode="json")
        try:
            new, changed = te.apply_amendment(cur.intake, cur.clause_changed_in, cur.amendments, cur.revision,
                                              cur.revision_sha256, am)
        except te.AmendmentError as err:
            raise N0Error(409 if err.code in ("AMENDMENT_BASE_MISMATCH", "AMENDMENT_SEQUENCE") else 422,
                          err.code, err.message) from err
        self._check_upstream(t, new)
        return self._store_revision(p, project_id, cur.tender_id, cur.revision + 1, new, changed,
                                    cur.amendments + [am])

    def tender_view(self, tenant: str, project_id: str) -> dict:
        revs = self._revisions(tenant, project_id)
        if not revs:
            raise N0Error(404, "NO_TENDER", f"project {project_id} has no N6 tender")
        cur = revs[-1]
        return {"tender": dump(cur), "revisions": [{"revision": r.revision, "revision_sha256": r.revision_sha256,
                                                    "recorded_by": r.recorded_by,
                                                    "recorded_at": r.recorded_at.isoformat()} for r in revs],
                "data_origin": "SYNTHETIC", "data_label": SYNTHETIC_TENDER_LABEL, "portal": NO_PORTAL_NOTE}

    # ==========================================================================================
    # N6.2 / N6.3 evidence and compliance matrix
    # ==========================================================================================
    def submit_evidence(self, p: Principal, project_id: str, req: EvidenceSubmission) -> dict:
        t = p.tenant_id
        cur = self._require(t, project_id)
        if req.tender_revision_sha256 != cur.revision_sha256:
            raise N0Error(409, "TENDER_REVISION_STALE", f"evidence must be bound to the current revision "
                                                        f"{cur.revision} ({cur.revision_sha256[:12]}…)")
        clauses = {c["clause_id"]: c for c in cur.intake["clauses"]}
        docs = {d["doc_id"] for d in cur.intake["required_documents"]}
        if (req.claims or req.documents) and not p.has("commercial_operator"):
            raise N0Error(403, "ROLE_REQUIRED", "claims and document status need commercial_operator")
        for c in req.claims:
            if c.clause_id not in clauses:
                raise N0Error(422, "UNKNOWN_CLAUSE", f"{c.clause_id} is not a clause of revision {cur.revision}")
        for d in req.documents:
            if d.doc_id not in docs:
                raise N0Error(422, "UNKNOWN_DOCUMENT", f"{d.doc_id} is not a required document of revision {cur.revision}")
        if req.checks:
            current = te.matrix(cur.intake, cur.clause_changed_in, self._submissions(t, cur.tender_id),
                                lambda ref: (True, "ok"))
            rows = {r["clause_id"]: r for r in current["clauses"]}
            new_claims = {c.clause_id for c in req.claims}
            for k in req.checks:
                if k.clause_id not in clauses:
                    raise N0Error(422, "UNKNOWN_CLAUSE", f"{k.clause_id} is not a clause of revision {cur.revision}")
                if p.principal_id != clauses[k.clause_id]["reviewer_owner"]:
                    raise N0Error(403, "NOT_CLAUSE_OWNER", f"{k.clause_id} is owned by "
                                                           f"{clauses[k.clause_id]['reviewer_owner']}")
                claim = (rows.get(k.clause_id) or {}).get("claim")
                if k.clause_id in new_claims or claim is None or rows[k.clause_id]["evidence_status"] == "STALE":
                    raise N0Error(409, "NOTHING_TO_CHECK", f"{k.clause_id} has no current claim to verify")
                if claim["claimed_by"] == p.principal_id:
                    raise N0Error(403, "SEPARATION_OF_DUTIES", f"{k.clause_id}: the owner cannot verify a claim they made")
        rec = {"evidence_id": new_id("N6EV"), "tender_id": cur.tender_id, "tender_revision": cur.revision,
               "tender_revision_sha256": cur.revision_sha256, "submitted_by": p.principal_id,
               "submitted_at": self.clock().isoformat(), "claims": [c.model_dump(mode="json") for c in req.claims],
               "checks": [k.model_dump(mode="json") for k in req.checks],
               "documents": [d.model_dump(mode="json") for d in req.documents], "synthetic": True}
        with self.db.session() as s:
            s.add(N6TenderEvidenceRow(evidence_id=rec["evidence_id"], tenant_id=t, project_id=project_id,
                                      tender_id=cur.tender_id, record=rec))
            self._event(s, t, project_id, "EVIDENCE_SUBMITTED", p.principal_id, evidence_id=rec["evidence_id"],
                        claims=len(req.claims), checks=len(req.checks), documents=len(req.documents))
            self._audit(s, p, "N6_TENDER_EVIDENCE", f"n6_tender:{cur.tender_id}@{cur.revision}",
                        {"evidence_id": rec["evidence_id"], "claims": [c.clause_id for c in req.claims],
                         "checks": [k.clause_id for k in req.checks]})
        return {"evidence_id": rec["evidence_id"], **self.compliance_matrix(t, project_id)}

    def compliance_matrix(self, tenant: str, project_id: str) -> dict:
        cur = self._require(tenant, project_id)
        m = self._matrix(tenant, cur)
        findings = te.compliance_findings(cur.intake, m, self.clock())
        return {"project_id": project_id, "tender_id": cur.tender_id, "tender_revision": cur.revision,
                "tender_revision_sha256": cur.revision_sha256, **m, "findings": findings,
                "matrix_sha256": sha256_hex(canonical_json(m)), "data_origin": "SYNTHETIC",
                "data_label": SYNTHETIC_TENDER_LABEL, "portal": NO_PORTAL_NOTE}

    # ==========================================================================================
    # N6.1 – N6.5 evaluation (called by CommercialService.assess)
    # ==========================================================================================
    def evaluate(self, tenant: str, project_id: str, terms: dict, basis: str, cost: Optional[Decimal],
                 target: Optional[Decimal], terms_note: Optional[str] = None) -> Optional[dict]:
        cur = self.current(tenant, project_id)
        if cur is None:
            return None
        intake = cur.intake
        subs = self._submissions(tenant, cur.tender_id)
        m = self._matrix(tenant, cur)
        now = self.clock()
        findings = te.compliance_findings(intake, m, now)
        ok, why = self._source_ok(tenant, intake["source"]["source_id"])
        if not ok:
            findings.insert(0, te.finding("TENDER_SOURCE_REVOKED", why))
        ctx = {"cost_basis": basis, "project_cost": cost, "unit_price": terms["unit_price"], "quantity": terms["quantity"],
               "min_margin_policy_pct": None, "target_margin": target, "cash_min_balance": None, "cash_buffer": None}
        dossier = None
        if basis == "N7_REVIEWED_DOSSIER":
            fin = self.state.n7f
            dossier = fin.current_dossier(tenant, project_id)
            pl = dossier["payload"]
            ctx.update(min_margin_policy_pct=pl["min_margin_policy_pct"], cash_min_balance=pl["cash"]["min_balance"],
                       cash_buffer=pl["cash"]["minimum_cash_buffer"],
                       target_margin=target if target is not None else pl["target_margin"])
        risk, rf = te.commercial_risk(intake, ctx)
        findings += rf
        if terms_note:
            findings.append(te.finding("N7_COST_BASIS_REQUIRED", terms_note))
        findings.append(te.finding("SYNTHETIC_TENDER", SYNTHETIC_TENDER_LABEL))
        findings.append(te.finding("NO_EXTERNAL_SUBMISSION", NO_PORTAL_NOTE))
        due = te.as_datetime(intake["bid_due_at"])
        return {"tender_id": cur.tender_id, "revision": cur.revision, "revision_sha256": cur.revision_sha256,
                "source_document_sha256": intake["source"]["document_sha256"],
                "evidence_head": subs[-1]["evidence_id"] if subs else None, "evidence_count": len(subs),
                "matrix_summary": m["summary"], "matrix_sha256": sha256_hex(canonical_json(m)),
                "commercial_risk": risk,
                "cost_basis_ref": f"{dossier['artifact_id']}@{dossier['revision']}" if dossier else None,
                "deadlines": {"bid_due_at": due.isoformat(),
                              "internal_deadline": (due - timedelta(days=intake["prep_buffer_days"])).isoformat(),
                              "evaluated_at": now.isoformat()},
                "findings": findings, "recommendation": te.decide(findings), "engine_version": te.ENGINE_VERSION,
                "data_origin": "SYNTHETIC", "data_label": SYNTHETIC_TENDER_LABEL}

    def live_reasons(self, tenant: str, a) -> list[str]:
        if not getattr(a, "tender", None):
            return []
        reasons = []
        cur = self.current(tenant, a.project_id)
        if cur is None or cur.revision_sha256 != a.tender["revision_sha256"]:
            reasons.append(f"tender amended: revision {cur.revision if cur else '?'} replaces "
                           f"{a.tender['revision']}")
        subs = self._submissions(tenant, a.tender["tender_id"])
        if (subs[-1]["evidence_id"] if subs else None) != a.tender["evidence_head"]:
            reasons.append("new tender evidence since the assessment")
        if self.clock() >= te.as_datetime(a.tender["deadlines"]["bid_due_at"]):
            reasons.append("the bid due date has passed")
        if cur is not None:
            ok, why = self._source_ok(tenant, cur.intake["source"]["source_id"])
            if not ok:
                reasons.append(f"tender source revoked: {why}")
        return reasons

    # ==========================================================================================
    # N6.5 pricing sensitivity (non-mutating)
    # ==========================================================================================
    def _locked_assessment(self, tenant: str, project_id: str, sha: Optional[str]):
        a = self.state.n6c._latest(tenant, project_id)
        if a is None or not a.tender:
            raise N0Error(409, "ASSESSMENT_REQUIRED", "assess the project (with its tender) first")
        if sha is not None and sha != a.assessment_sha256:
            raise N0Error(409, "STALE_ASSESSMENT", f"the current assessment is {a.assessment_id}")
        return a

    def sensitivity(self, p: Principal, project_id: str, req: PriceSensitivityRequest) -> dict:
        t = p.tenant_id
        a = self._locked_assessment(t, project_id, req.assessment_sha256)
        risk = a.tender["commercial_risk"]
        if risk.get("project_cost") is None:
            raise N0Error(409, "N7_COST_BASIS_REQUIRED", "sensitivity needs the LIVE reviewed N7 project cost")
        terms_before = self.state.n6c.terms(t, a.terms_id)["terms_sha256"]
        results = te.sensitivity(risk, [s.model_dump(mode="json") for s in req.scenarios])
        terms_after = self.state.n6c.terms(t, a.terms_id)["terms_sha256"]
        latest = self.state.n6c._latest(t, project_id)
        run = {"run_id": new_id("N6SR"), "project_id": project_id, "assessment_id": a.assessment_id,
               "assessment_sha256": a.assessment_sha256, "tender_revision_sha256": a.tender["revision_sha256"],
               "base": {k: risk[k] for k in ("revenue", "unit_price", "quantity", "project_cost",
                                             "contribution_margin_pct", "min_margin_policy_pct", "p_min_unit",
                                             "performance_security_pct", "emd_amount", "security_exposure",
                                             "cash_headroom")},
               "base_quotation": {"terms_id": a.terms_id, "terms_version": a.terms_version, "terms_sha256": terms_after,
                                  "unit_price": risk["unit_price"], "revenue": risk["revenue"]},
               "scenarios": results, "non_mutating": True,
               "base_unchanged": terms_before == terms_after == a.terms_sha256 and
               latest.assessment_sha256 == a.assessment_sha256,
               "requested_by": p.principal_id, "requested_at": self.clock().isoformat(),
               "data_origin": "SYNTHETIC", "note": "Scenario arithmetic on the locked base; the quotation, terms and "
                                                   "assessment are unchanged. Not a price offer."}
        run["run_sha256"] = sha256_hex(canonical_json(run))
        with self.db.session() as s:
            s.add(N6SensitivityRunRow(run_id=run["run_id"], tenant_id=t, project_id=project_id,
                                      assessment_id=a.assessment_id, record=run))
            self._event(s, t, project_id, "SENSITIVITY_RUN", p.principal_id, run_id=run["run_id"],
                        scenarios=len(results))
        return run

    def _runs(self, tenant: str, assessment_id: str) -> list[dict]:
        with self.db.session() as s:
            return [r.record for r in s.scalars(select(N6SensitivityRunRow).where(
                N6SensitivityRunRow.tenant_id == tenant, N6SensitivityRunRow.assessment_id == assessment_id)
                .order_by(N6SensitivityRunRow.created_at))]

    # ==========================================================================================
    # N6.6 independent review and the version-locked bid package
    # ==========================================================================================
    def _reviews(self, tenant: str, assessment_id: str) -> list[dict]:
        with self.db.session() as s:
            return [r.record for r in s.scalars(select(N6TenderReviewRow).where(
                N6TenderReviewRow.tenant_id == tenant, N6TenderReviewRow.assessment_id == assessment_id)
                .order_by(N6TenderReviewRow.created_at))]

    def preparers(self, tenant: str, a) -> list[str]:
        who = {a.assessed_by, self.state.n6c.terms(tenant, a.terms_id, a.terms_version)["recorded_by"]}
        who |= {r.recorded_by for r in self._revisions(tenant, a.project_id)}
        who |= {s["submitted_by"] for s in self._submissions(tenant, a.tender["tender_id"])
                if s["claims"] or s["documents"]}
        return sorted(who)

    def review(self, p: Principal, project_id: str, req: N6TenderReview) -> N6TenderReviewRecord:
        t = p.tenant_id
        com = self.state.n6c
        rows = com._history(t, project_id)
        a = rows[-1] if rows else None
        if a is None or not a.tender:
            raise N0Error(409, "ASSESSMENT_REQUIRED", "no tender assessment to review")
        if req.assessment_sha256 != a.assessment_sha256:
            if any(x.assessment_sha256 == req.assessment_sha256 for x in rows[:-1]):
                raise N0Error(409, "STALE_REVIEW", f"that assessment is superseded by {a.assessment_id}")
            raise N0Error(409, "ASSESSMENT_HASH_MISMATCH", "the review must quote the current assessment SHA-256")
        com.verify(a)
        cur = self._require(t, project_id)
        if req.tender_revision_sha256 != a.tender["revision_sha256"] or cur.revision_sha256 != a.tender["revision_sha256"]:
            raise N0Error(409, "TENDER_REVISION_STALE", "the tender revision hash does not match the assessed and "
                                                        "current revision")
        if self._reviews(t, a.assessment_id):
            raise N0Error(409, "DUPLICATE_REVIEW", f"assessment {a.assessment_id} has already been reviewed")
        reasons = com.live_reasons(t, a)
        if reasons:
            raise N0Error(409, "STALE_REVIEW", "; ".join(reasons))
        if p.principal_id in self.preparers(t, a):
            raise N0Error(403, "SEPARATION_OF_DUTIES", "the internal approver cannot be a terms, tender, evidence or "
                                                       "assessment author")
        rec_ = a.tender["recommendation"]
        if req.decision == "APPROVED" and rec_ != "BID_CANDIDATE_FOR_INTERNAL_REVIEW":
            raise N0Error(409, "NOT_A_BID_CANDIDATE", f"the assessment recommends {rec_}; only a bid candidate can be "
                                                      "approved for internal packaging")
        review_id = new_id("N6TR")
        with self.db.session() as s:
            ev = Repository(s).append_approval(
                tenant_id=t, artifact_id=f"n6-assessment:{a.assessment_id}", exact_revision=a.assessment_sha256[:32],
                approver_id=p.principal_id, approver_role=APPROVER_ROLE, decision=req.decision,
                scope="EVIDENCE_ATTESTATION",
                reason=f"{req.reason[:300]} | SYNTHETIC internal review | tender {a.tender['revision_sha256'][:12]}")
        package = self._package(p, a, cur, review_id, ev) if req.decision == "APPROVED" else None
        rv = N6TenderReviewRecord(**req.model_dump(), review_id=review_id, tenant_id=t, project_id=project_id,
                                  tender_id=a.tender["tender_id"], assessment_id=a.assessment_id,
                                  reviewer=p.principal_id, approval_event_id=ev.approval_id, package=package,
                                  reviewed_at=self.clock())
        with self.db.session() as s:
            s.add(N6TenderReviewRow(review_id=review_id, tenant_id=t, project_id=project_id,
                                    assessment_id=a.assessment_id, record=dump(rv)))
            self._event(s, t, project_id, f"REVIEW_{req.decision}", p.principal_id, review_id=review_id,
                        package=(package or {}).get("status"))
            self._audit(s, p, f"N6_TENDER_REVIEW_{req.decision}", f"n6_assessment:{a.assessment_id}",
                        {"review_id": review_id, "approval_id": ev.approval_id,
                         "package": None if package is None else {k: package[k] for k in
                                                                  ("package_id", "status", "artifact", "n0_decision")}})
        return rv

    def _package(self, p: Principal, a, cur: TenderRevisionRecord, review_id: str, approval) -> dict:
        t = p.tenant_id
        risk, tender = a.tender["commercial_risk"], a.tender
        m = self._matrix(t, cur)
        terms = self.state.n6c.terms(t, a.terms_id, a.terms_version)
        dossier_ref = tender["cost_basis_ref"]
        dossier_row, dossier = self._artifact(t, dossier_ref)
        tech: list[dict] = []
        refs = {c["upstream_ref"].split("#")[0] for c in cur.intake["clauses"] if c.get("upstream_ref")}
        refs |= {r for row in m["clauses"] for r in ((row["claim"] or {}).get("evidence_refs") or [])
                 if not r.startswith("DOC:")}
        if cur.intake.get("opportunity_ref"):
            refs.add(cur.intake["opportunity_ref"])
        for ref in sorted(refs):
            row, _ = self._artifact(t, ref)
            if row is not None:
                tech.append({"ref": f"{row.artifact_id}@{row.revision}", "artifact_type": row.artifact_type,
                             "payload_sha256": row.payload_sha256})
        docs = [d for d in m["documents"] if d["status"] == "PREPARED"]
        runs = self._runs(t, a.assessment_id)
        entries = [{"name": f"tender_revision:{cur.tender_id}@{cur.revision}", "sha256": cur.revision_sha256},
                   {"name": "tender_source_document", "sha256": cur.intake["source"]["document_sha256"]}]
        entries += [{"name": f"amendment:{am['amendment_no']}", "sha256": am["source_document_sha256"]}
                    for am in cur.amendments]
        entries += [{"name": f"assessment:{a.assessment_id}", "sha256": a.assessment_sha256},
                    {"name": f"terms:{a.terms_id}@{a.terms_version}", "sha256": terms["terms_sha256"]},
                    {"name": f"cost_basis:{dossier_ref}", "sha256": dossier_row.payload_sha256},
                    {"name": "compliance_matrix", "sha256": sha256_hex(canonical_json(m))},
                    {"name": f"approval:{approval.approval_id}", "sha256": approval.event_hash}]
        entries += [{"name": f"technical_ref:{x['ref']}", "sha256": x["payload_sha256"]} for x in tech]
        entries += [{"name": f"document:{d['doc_id']}", "sha256": d["file_sha256"]} for d in docs]
        if runs:
            entries.append({"name": f"sensitivity_run:{runs[-1]['run_id']}", "sha256": runs[-1]["run_sha256"]})
        s = m["summary"]
        payload = {
            "proposal_id": "N6P-" + sha256_hex(canonical_json({"a": a.assessment_id, "r": review_id}))[:24],
            "project_id": a.project_id, "tender_id": cur.tender_id, "tender_revision": cur.revision,
            "tender_revision_sha256": cur.revision_sha256, "assessment_id": a.assessment_id,
            "assessment_sha256": a.assessment_sha256, "review_id": review_id, "approved_by": p.principal_id,
            "prepared_by": self.preparers(t, a), "bid_recommendation": tender["recommendation"],
            "data_origin": "SYNTHETIC", "data_label": SYNTHETIC_TENDER_LABEL, "binding": False,
            "external_submission": "NOT_PERFORMED", "proposal_scope": NONBINDING_PROPOSAL_LABEL,
            "currency": cur.intake["currency"], "unit_price": risk["unit_price"], "quantity": risk["quantity"],
            "revenue": risk["revenue"], "project_cost": risk["project_cost"], "cost_basis_ref": dossier_ref,
            "contribution_margin_pct": risk["contribution_margin_pct"],
            "min_margin_policy_pct": risk["min_margin_policy_pct"],
            "performance_security_pct": risk["performance_security_pct"], "emd_amount": risk["emd_amount"],
            "security_exposure": risk["security_exposure"], "cash_min_balance": risk["cash_min_balance"],
            "cash_buffer": risk["cash_buffer"], "cash_headroom": risk["cash_headroom"],
            "mandatory_clauses": s["mandatory"], "mandatory_verified": s["mandatory_verified"],
            "required_documents": s["required_documents"], "documents_prepared": s["documents_prepared"],
            "entries": entries}
        aid = f"N6P-{a.project_id}"
        sha = sha256_hex(canonical_json(payload))
        with self.db.session() as ss:
            top = Repository(ss).latest_revision(t, aid)
            rev = _next_revision(top.revision if top else None, top.payload_sha256 if top else None, sha)
        art = Artifact(tenant_id=t, project_id=a.project_id, artifact_id=aid, artifact_type="COMMERCIAL_PROPOSAL",
                       source_id=cur.intake["source"]["source_id"], processing_purpose="COMMERCIAL",
                       release_stage="CONCEPT", revision=rev, synthetic=True, source_sha256=sha, payload=payload,
                       source_artifact_ids=sorted({dossier_ref} | {x["ref"] for x in tech}))
        res = self.pipeline.evaluate(self._svc(p), EvaluateRequest(artifact=art, origin_node="N6"))
        d = res.decision
        rev = res.canonical_artifact.revision if res.canonical_artifact else rev
        pkg = {"package_id": new_id("N6BP"), "project_id": a.project_id, "artifact": f"{aid}@{rev}",
               "n0_decision": d.decision, "violated_codes": sorted({v.code for v in d.violated_rules}),
               "allowed_destinations": d.allowed_destinations, "manifest": payload, "manifest_sha256": sha,
               "technical_references": tech, "declared_documents": docs,
               "financial_assumptions": {k: risk[k] for k in ("project_cost", "revenue", "contribution_margin_pct",
                                                              "min_margin_policy_pct", "p_min_unit",
                                                              "performance_security_pct", "emd_amount",
                                                              "security_exposure", "cash_min_balance", "cash_buffer",
                                                              "cash_headroom")} | {"funding": "SIMULATED (N7)"},
               "approval_records": [{"approval_id": approval.approval_id, "scope": approval.scope,
                                     "approver": approval.approver_id, "event_hash": approval.event_hash,
                                     "synthetic": True}],
               "binding": False, "external_submission": "NOT_PERFORMED", "data_origin": "SYNTHETIC",
               "labels": [NONBINDING_PROPOSAL_LABEL, SYNTHETIC_TENDER_LABEL, NO_PORTAL_NOTE],
               "created_at": self.clock().isoformat()}
        if d.decision == "PASS":
            try:
                with self.db.session() as ss:
                    ap = record_approval(Repository(ss), p, ApprovalRequest(
                        artifact_id=aid, exact_revision=rev, scope="RELEASE", decision="APPROVED",
                        reason=f"internal, nonbinding bid package locked ({a.assessment_sha256[:12]}); no external "
                               "submission"), self.clock(), self.store)
                pkg["approval_records"].append({"approval_id": ap.approval_event.approval_id, "scope": "RELEASE",
                                                "approver": p.principal_id, "event_hash": ap.approval_event.event_hash,
                                                "synthetic": True})
                pkg["status"] = "LOCKED"
            except N0Error as err:
                pkg.update(status="REFUSED", reason=f"{err.code}: {err.message}")
        else:
            pkg.update(status="REFUSED", reason=f"N0 decision {d.decision}: {d.explanation}"[:1000])
        with self.db.session() as ss:
            ss.add(N6BidPackageRow(package_id=pkg["package_id"], tenant_id=t, project_id=a.project_id,
                                   status=pkg["status"], record=pkg))
            if pkg["status"] == "LOCKED":
                Repository(ss).add_edge(t, f"n6_assessment:{a.assessment_id}", f"artifact:{aid}@{rev}",
                                        "PACKAGED_AS", node="N6")
        return {k: pkg[k] for k in ("package_id", "artifact", "status", "n0_decision", "violated_codes",
                                    "manifest_sha256")}

    def bid_package(self, tenant: str, project_id: str) -> dict:
        with self.db.session() as s:
            rows = [r.record for r in s.scalars(select(N6BidPackageRow).where(
                N6BidPackageRow.tenant_id == tenant, N6BidPackageRow.project_id == project_id)
                .order_by(N6BidPackageRow.created_at))]
        locked = [r for r in rows if r["status"] == "LOCKED"]
        if not locked:
            raise N0Error(404, "NO_BID_PACKAGE", f"project {project_id} has no reviewed internal bid package")
        pkg = locked[-1]
        aid, rev = _split(pkg["artifact"])
        with self.db.session() as s:
            row = Repository(s).get_artifact(tenant, aid, rev)
        integrity = {"manifest_sha256_recomputed": sha256_hex(canonical_json(pkg["manifest"])),
                     "n0_payload_sha256": row.payload_sha256 if row else None}
        integrity["verified"] = integrity["manifest_sha256_recomputed"] == pkg["manifest_sha256"] == \
            integrity["n0_payload_sha256"]
        com = self.state.n6c
        latest = com._latest(tenant, project_id)
        reasons = []
        if latest is None or latest.assessment_id != pkg["manifest"]["assessment_id"]:
            reasons.append("a newer N6 assessment exists")
        elif com.live_reasons(tenant, latest):
            reasons += com.live_reasons(tenant, latest)
        return {"schema_version": "N6BidPackage.v1", "title": "Nonbinding Commercial Proposal (internal)",
                **pkg, "version": len(locked), "integrity": integrity,
                "live_status": "STALE" if reasons else "LOCKED", "stale_reasons": reasons}


__all__ = ["TenderService", "N6_TENDER_TABLES", "APPROVER_ROLE"]
