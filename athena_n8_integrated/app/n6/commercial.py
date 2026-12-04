"""N6 commercial review (append-only): customer terms and internal margin / price-floor assessment.

    terms     a commercial_operator records the customer unit price, quantity and dated receipt
              schedule. Re-posting a terms_id creates a new version; N7 analyzes against the newest one.
    assess    computes revenue, contribution margin and P_min for the current terms version from the best
              available cost basis:
                  N7_REVIEWED_DOSSIER  the LIVE N0-released N7 FINANCE_DOSSIER (adjusted project cost:
                                       material + development + manufacturing + allowances + contingency)
                  N7_REVIEW_PENDING    an N7 assessment exists but no live reviewed dossier
                  N5_BASIC_SNAPSHOT    only the N5 indicative material cost (N6 bid input) is known
                  NO_COST_BASIS
              Only the first is COMMERCIAL_REVIEW_READY. Everything here is internal and nonbinding: there
              is no bid, tender or quotation release endpoint.
    live      when N7 costs change after an N6 assessment (new N7 assessment or dossier, N5 / terms
              revision, STALE dossier), the assessment reads REASSESSMENT_REQUIRED until N6 reassesses.
    tender    (N6 v2) when the project has a synthetic tender (``app/n6/tender.py``), ``assess`` also embeds
              the N6.1–N6.5 tender evaluation (compliance matrix, documents, deadlines, margin vs N7 policy,
              security / EMD exposure vs simulated N7 cash headroom, bid / no-bid recommendation), records the
              exact source revisions it used and seals the record with ``assessment_sha256``. An amendment,
              new evidence or a passed due date makes it REASSESSMENT_REQUIRED.
"""
from __future__ import annotations

from datetime import date, datetime  # noqa: F401  (date is used in a field annotation named date)
from decimal import Decimal
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import DateTime, Index, Integer, String, event, select
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import DDL

from ..db import Base, JSONType, append_only_ddl
from ..errors import N0Error
from ..models import BidRecommendation, utcnow
from ..repository import Repository, dump, new_id
from ..rules import canonical_json, contribution_margin_pct, minimum_selling_price, sha256_hex
from ..security import Principal
from .service import N6IntakeRow

_ID = r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$"
NONBINDING_COMMERCIAL_LABEL = ("INTERNAL COMMERCIAL REVIEW - NONBINDING: margin and price-floor analysis only. Not a "
                               "quotation, bid, tender submission or customer commitment.")
CostBasis = Literal["N7_REVIEWED_DOSSIER", "N7_REVIEW_PENDING", "N5_BASIC_SNAPSHOT", "NO_COST_BASIS"]


class N6TermsRow(Base):
    __tablename__ = "n6_terms"
    terms_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    record: Mapped[dict] = mapped_column(JSONType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class N6AssessmentRow(Base):
    __tablename__ = "n6_assessments"
    assessment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    record: Mapped[dict] = mapped_column(JSONType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    __table_args__ = (Index("ix_n6_assessment_project", "tenant_id", "project_id"),)


class N6CommercialEventRow(Base):
    __tablename__ = "n6_commercial_events"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    project_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    record: Mapped[dict] = mapped_column(JSONType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


N6_COMMERCIAL_TABLES = ("n6_assessments", "n6_commercial_events", "n6_terms")
for _name in N6_COMMERCIAL_TABLES:
    for _dialect in ("postgresql", "sqlite"):
        for _stmt in append_only_ddl(_name, _dialect):
            event.listen(Base.metadata.tables[_name], "after_create", DDL(_stmt).execute_if(dialect=_dialect))


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReceiptMilestone(_Strict):
    movement_id: str = Field(pattern=_ID)
    date: date
    amount: Decimal = Field(gt=0)
    milestone: str = Field(min_length=2, description="e.g. ADVANCE, ON_DELIVERY, NET_45")


class CommercialTermsRequest(_Strict):
    model_config = ConfigDict(extra="forbid", title="N6CommercialTerms")
    terms_id: str = Field(pattern=_ID)
    project_id: str = Field(pattern=_ID)
    prd_id: str = Field(pattern=_ID)
    customer_ref: str = Field(min_length=2, description="pseudonymous customer reference, never PII")
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    unit_price: Decimal = Field(gt=0)
    quantity: int = Field(ge=1)
    payment_terms: str = Field(min_length=3, description="human-readable, e.g. 30% advance, 70% net 45")
    receipts: list[ReceiptMilestone] = Field(min_length=1)
    synthetic: bool = False
    notes: Optional[str] = None


class N6Terms(CommercialTermsRequest):
    model_config = ConfigDict(extra="forbid", title="N6TermsRecord")
    tenant_id: str
    version: int
    terms_sha256: str
    binding: Literal[False] = False
    label: str = NONBINDING_COMMERCIAL_LABEL
    recorded_by: str
    recorded_at: datetime


class CommercialAssessRequest(_Strict):
    model_config = ConfigDict(extra="forbid", title="N6CommercialAssessRequest")
    terms_id: str = Field(pattern=_ID)
    target_margin: Optional[Decimal] = Field(default=None, ge=0, lt=Decimal("0.95"),
                                             description="defaults to the N7 dossier's target margin")
    reason: str = Field(default="commercial review", min_length=3)


class N6CommercialAssessment(_Strict):
    model_config = ConfigDict(extra="forbid", title="N6CommercialAssessment")
    assessment_id: str
    tenant_id: str
    project_id: str
    terms_id: str
    terms_version: int
    terms_sha256: str
    cost_basis: CostBasis
    cost_source: dict[str, Any]
    cost_scope: str
    project_cost: Optional[Decimal] = None
    revenue: Decimal
    contribution_margin_pct: Optional[Decimal] = None
    target_margin: Optional[Decimal] = None
    p_min_project: Optional[Decimal] = None
    p_min_unit: Optional[Decimal] = None
    unit_price: Decimal
    price_headroom_unit: Optional[Decimal] = None
    status: Literal["COMMERCIAL_REVIEW_READY", "PRICE_BELOW_FLOOR", "FINANCE_REVIEW_PENDING", "INDICATIVE_ONLY",
                    "NO_COST_BASIS"]
    findings: list[str]
    binding: Literal[False] = False
    label: str = NONBINDING_COMMERCIAL_LABEL
    supersedes: Optional[str] = None
    assessed_by: str
    assessed_at: datetime
    # N6 v2 tender execution (absent on projects without a tender and on pre-v2 records)
    tender: Optional[dict[str, Any]] = Field(default=None, description="N6.1–N6.5 tender evaluation")
    bid_recommendation: Optional[BidRecommendation] = None
    source_revisions: dict[str, Any] = Field(default_factory=dict, description="exact inputs this record is locked to")
    assessment_sha256: Optional[str] = Field(default=None, description="SHA-256 of the record without this field")


def assessment_hash(a: "N6CommercialAssessment") -> str:
    return sha256_hex(canonical_json({k: v for k, v in dump(a).items() if k != "assessment_sha256"}))


N6_COMMERCIAL_SCHEMAS = {"n6_commercial_terms": CommercialTermsRequest, "n6_terms_record": N6Terms,
                         "n6_commercial_assess_request": CommercialAssessRequest,
                         "n6_commercial_assessment": N6CommercialAssessment}


class CommercialService:
    def __init__(self, state) -> None:
        self.state, self.db, self.clock = state, state.db, state.clock

    def attach_finance(self, finance) -> None:
        finance.dossier_listeners.append(self.on_finance_event)

    # ------------------------------------------------------------------ terms
    def record_terms(self, p: Principal, req: CommercialTermsRequest) -> N6Terms:
        t = p.tenant_id
        ids = [r.movement_id for r in req.receipts]
        if len(set(ids)) != len(ids):
            raise N0Error(422, "DUPLICATE_MOVEMENT_ID", "receipt movement ids must be unique")
        body = req.model_dump(mode="json")
        sha = sha256_hex(canonical_json(body))
        with self.db.session() as s:
            prior = list(s.scalars(select(N6TermsRow).where(N6TermsRow.tenant_id == t,
                                                            N6TermsRow.terms_id == req.terms_id)
                                   .order_by(N6TermsRow.version)))
            if prior and prior[-1].record["terms_sha256"] == sha:
                raise N0Error(409, "DUPLICATE_TERMS", f"{req.terms_id} v{prior[-1].version} already has these terms")
            if prior and prior[-1].project_id != req.project_id:
                raise N0Error(409, "PROJECT_MISMATCH", f"{req.terms_id} belongs to project {prior[-1].project_id}")
            rec = N6Terms(**req.model_dump(), tenant_id=t, version=(prior[-1].version + 1) if prior else 1,
                          terms_sha256=sha, recorded_by=p.principal_id, recorded_at=self.clock())
            s.add(N6TermsRow(terms_id=rec.terms_id, version=rec.version, tenant_id=t, project_id=req.project_id,
                             record=dump(rec)))
            repo = Repository(s)
            repo.append_audit(tenant_id=t, event_type="N6_TERMS_RECORDED", actor_id=p.principal_id,
                              actor_roles=p.roles, subject=f"n6_terms:{rec.terms_id}@{rec.version}",
                              details={"project_id": req.project_id, "terms_sha256": sha})
            if prior:
                self._event(s, t, req.project_id, "TERMS_REVISED", p.principal_id,
                            terms=f"{rec.terms_id}@{rec.version}")
        return rec

    def terms(self, tenant: str, terms_id: str, version: Optional[int] = None) -> dict:
        with self.db.session() as s:
            q = select(N6TermsRow).where(N6TermsRow.tenant_id == tenant, N6TermsRow.terms_id == terms_id)
            if version is not None:
                q = q.where(N6TermsRow.version == version)
            row = s.scalars(q.order_by(N6TermsRow.version.desc())).first()
            if row is None:
                raise N0Error(404, "TERMS_NOT_FOUND", f"N6 terms {terms_id}{'' if version is None else f' v{version}'} "
                                                      "not found")
            return row.record

    # ------------------------------------------------------------------ assess
    def _event(self, s, tenant: str, project_id: str, status: str, actor: str, **details: Any) -> None:
        s.add(N6CommercialEventRow(event_id=new_id("N6CE"), tenant_id=tenant, project_id=project_id,
                                   record={"status": status, "actor": actor, "at": self.clock().isoformat(),
                                           **details}))
        s.flush()

    def _n5_snapshot(self, tenant: str, project_id: str, prd_id: str) -> Optional[dict]:
        with self.db.session() as s:
            for row in s.scalars(select(N6IntakeRow).where(N6IntakeRow.tenant_id == tenant)
                                 .order_by(N6IntakeRow.created_at.desc())):
                if row.record.get("prd_ref", "").split("@")[0] == f"PRD-{prd_id}":
                    art = Repository(s).get_artifact(tenant, *row.artifact_ref.split("@", 1))
                    if art is not None and art.project_id == project_id:
                        return row.record
        return None

    def _basis(self, tenant: str, project_id: str, prd_id: str) -> tuple[str, dict, Optional[Decimal], str]:
        fin = getattr(self.state, "n7f", None)
        cur = fin.current_dossier(tenant, project_id) if fin else None
        if cur and cur["status"] == "LIVE":
            return ("N7_REVIEWED_DOSSIER",
                    {"artifact": f"{cur['artifact_id']}@{cur['revision']}", "version": cur["version"],
                     "manifest_id": cur["manifest_id"], "payload_sha256": cur["payload_sha256"],
                     "assessment_sha256": cur["assessment_sha256"],
                     "target_margin": cur["payload"]["target_margin"], "n6_terms_ref": cur["payload"]["n6_terms_ref"]},
                    Decimal(cur["payload"]["revised_cost"]),
                    "N7 adjusted project cost: material + development + manufacturing + allowances + added costs + "
                    "contingency")
        pending = None
        if fin is not None:
            try:
                pending = fin.assessment(tenant, project_id)
            except N0Error:
                pending = None
        if pending is not None:
            a = pending["assessment"]
            return ("N7_REVIEW_PENDING", {"assessment_id": a["assessment_id"], "state": a["state"],
                                          "assessment_sha256": a["assessment_sha256"],
                                          "dossier": None if cur is None else {"status": cur["status"],
                                                                               "reasons": cur["stale_reasons"]}},
                    None, "no live reviewed N7 dossier: N6 cannot rely on N7 costs yet")
        snap = self._n5_snapshot(tenant, project_id, prd_id)
        if snap is not None:
            return ("N5_BASIC_SNAPSHOT", {"n6_bid_input": snap["intake_id"], "artifact": snap["artifact"]},
                    Decimal(snap["indicative_total"]),
                    "N5 indicative material cost ONLY (no NRE, manufacturing, allowances or contingency)")
        return "NO_COST_BASIS", {}, None, "no cost basis"

    def assess(self, p: Principal, project_id: str, req: CommercialAssessRequest) -> N6CommercialAssessment:
        t = p.tenant_id
        terms = self.terms(t, req.terms_id)
        if terms["project_id"] != project_id:
            raise N0Error(409, "PROJECT_MISMATCH", f"terms {req.terms_id} belong to project {terms['project_id']}")
        basis, src, cost, scope = self._basis(t, project_id, terms["prd_id"])
        qty, price = int(terms["quantity"]), Decimal(terms["unit_price"])
        revenue = price * qty
        findings: list[str] = []
        target = req.target_margin if req.target_margin is not None else (
            Decimal(src["target_margin"]) if basis == "N7_REVIEWED_DOSSIER" else None)
        margin = p_proj = p_unit = headroom = None
        if cost is not None:
            margin = contribution_margin_pct(revenue, cost)
            if target is not None:
                p_proj, p_unit = minimum_selling_price(cost, target), minimum_selling_price(cost, target, qty)
                headroom = price - p_unit
        if basis == "N7_REVIEWED_DOSSIER":
            if src["n6_terms_ref"] != f"{terms['terms_id']}@{terms['version']}":
                findings.append(f"the N7 dossier priced terms {src['n6_terms_ref']}; current terms are "
                                f"{terms['terms_id']}@{terms['version']}")
                status = "FINANCE_REVIEW_PENDING"
            elif headroom is not None and headroom < 0:
                findings.append(f"unit price {price} is below the price floor {p_unit} at target margin {target}")
                status = "PRICE_BELOW_FLOOR"
            else:
                status = "COMMERCIAL_REVIEW_READY"
        elif basis == "N7_REVIEW_PENDING":
            findings.append("N7 finance review pending or the reviewed dossier is STALE; reassess after approval")
            status = "FINANCE_REVIEW_PENDING"
        elif basis == "N5_BASIC_SNAPSHOT":
            findings.append("material-only snapshot: margin and price floor overstate profitability")
            status = "INDICATIVE_ONLY"
        else:
            status = "NO_COST_BASIS"
        tsvc = getattr(self.state, "n6t", None)
        terms_note = findings[0] if basis == "N7_REVIEWED_DOSSIER" and status == "FINANCE_REVIEW_PENDING" else None
        tender = tsvc.evaluate(t, project_id, terms, basis, cost, target, terms_note) if tsvc else None
        sources = {"terms": {"ref": f"{terms['terms_id']}@{terms['version']}", "sha256": terms["terms_sha256"]},
                   "cost_basis": {"basis": basis, **{k: src[k] for k in ("artifact", "payload_sha256",
                                                                         "assessment_sha256") if k in src}}}
        if tender is not None:
            sources["tender"] = {"ref": f"{tender['tender_id']}@{tender['revision']}",
                                 "sha256": tender["revision_sha256"], "evidence_head": tender["evidence_head"],
                                 "compliance_matrix_sha256": tender["matrix_sha256"]}
        with self.db.session() as s:
            prev = s.scalars(select(N6AssessmentRow).where(N6AssessmentRow.tenant_id == t,
                                                           N6AssessmentRow.project_id == project_id)
                             .order_by(N6AssessmentRow.created_at.desc())).first()
            rec = N6CommercialAssessment(
                assessment_id=new_id("N6CA"), tenant_id=t, project_id=project_id, terms_id=terms["terms_id"],
                terms_version=terms["version"], terms_sha256=terms["terms_sha256"], cost_basis=basis, cost_source=src,
                cost_scope=scope, project_cost=cost, revenue=revenue, contribution_margin_pct=margin,
                target_margin=target, p_min_project=p_proj, p_min_unit=p_unit, unit_price=price,
                price_headroom_unit=headroom, status=status, findings=findings,
                supersedes=prev.assessment_id if prev else None, assessed_by=p.principal_id, assessed_at=self.clock(),
                tender=tender, bid_recommendation=tender["recommendation"] if tender else None,
                source_revisions=sources)
            rec = rec.model_copy(update={"assessment_sha256": assessment_hash(rec)})
            s.add(N6AssessmentRow(assessment_id=rec.assessment_id, tenant_id=t, project_id=project_id,
                                  record=dump(rec)))
            repo = Repository(s)
            if basis == "N7_REVIEWED_DOSSIER":
                repo.add_edge(t, f"artifact:{src['artifact']}", f"n6_assessment:{rec.assessment_id}", "COSTED_BY",
                              node="N6")
            self._event(s, t, project_id, "REASSESSED" if prev else "ASSESSED", p.principal_id,
                        assessment_id=rec.assessment_id, cost_basis=basis)
            if tender is not None:
                repo.add_edge(t, f"n6_tender:{tender['tender_id']}@{tender['revision']}",
                              f"n6_assessment:{rec.assessment_id}", "ASSESSED_BY", node="N6")
            repo.append_audit(tenant_id=t, event_type="N6_COMMERCIAL_ASSESSED", actor_id=p.principal_id,
                              actor_roles=p.roles, subject=f"n6_assessment:{rec.assessment_id}",
                              details={"project_id": project_id, "cost_basis": basis, "status": status,
                                       "bid_recommendation": rec.bid_recommendation,
                                       "assessment_sha256": rec.assessment_sha256, "reason": req.reason[:200]})
        return rec

    # ------------------------------------------------------------------ live status
    def _history(self, tenant: str, project_id: str) -> list[N6CommercialAssessment]:
        with self.db.session() as s:
            return [N6CommercialAssessment.model_validate(r.record) for r in s.scalars(
                select(N6AssessmentRow).where(N6AssessmentRow.tenant_id == tenant,
                                              N6AssessmentRow.project_id == project_id)
                .order_by(N6AssessmentRow.created_at, N6AssessmentRow.assessment_id))]

    def _latest(self, tenant: str, project_id: str) -> Optional[N6CommercialAssessment]:
        rows = self._history(tenant, project_id)
        return rows[-1] if rows else None

    @staticmethod
    def verify(a: N6CommercialAssessment) -> None:
        """Hash lock: the stored record must still hash to its ``assessment_sha256``."""
        if a.assessment_sha256 is None or assessment_hash(a) != a.assessment_sha256:
            raise N0Error(409, "ASSESSMENT_INTEGRITY", f"assessment {a.assessment_id} does not match its SHA-256 seal")

    def live_reasons(self, tenant: str, a: N6CommercialAssessment) -> list[str]:
        reasons = []
        terms = self.terms(tenant, a.terms_id)
        if terms["version"] != a.terms_version:
            reasons.append(f"terms revised to v{terms['version']}")
        fin = getattr(self.state, "n7f", None)
        cur = fin.current_dossier(tenant, a.project_id) if fin else None
        if a.cost_basis == "N7_REVIEWED_DOSSIER":
            if cur is None or cur["payload_sha256"] != a.cost_source.get("payload_sha256"):
                reasons.append("N7 released a new finance dossier: costs changed after this assessment")
            elif cur["status"] != "LIVE":
                reasons.append("the N7 dossier is STALE: " + "; ".join(cur["stale_reasons"]))
        elif cur is not None and cur["status"] == "LIVE":
            reasons.append("a reviewed N7 dossier is now available: reassess on the adjusted project cost")
        if fin is not None and a.cost_basis in ("N7_REVIEWED_DOSSIER", "N7_REVIEW_PENDING"):
            try:
                latest = fin.assessment(tenant, a.project_id)["assessment"]["assessment_sha256"]
            except N0Error:
                latest = None
            if latest and latest != a.cost_source.get("assessment_sha256"):
                reasons.append("N7 costs changed after this assessment (new N7 assessment)")
        tsvc = getattr(self.state, "n6t", None)
        if tsvc is not None:
            reasons += tsvc.live_reasons(tenant, a)
        return list(dict.fromkeys(reasons))

    def view(self, tenant: str, project_id: str) -> dict:
        a = self._latest(tenant, project_id)
        if a is None:
            raise N0Error(404, "NO_COMMERCIAL_ASSESSMENT", f"project {project_id} has no N6 commercial assessment")
        reasons = self.live_reasons(tenant, a)
        with self.db.session() as s:
            events = [r.record for r in s.scalars(select(N6CommercialEventRow).where(
                N6CommercialEventRow.tenant_id == tenant, N6CommercialEventRow.project_id == project_id)
                .order_by(N6CommercialEventRow.created_at, N6CommercialEventRow.event_id))]
        return {"assessment": dump(a), "live_status": "REASSESSMENT_REQUIRED" if reasons else a.status,
                "reassessment_reasons": reasons, "events": events, "binding": False,
                "bid_recommendation": a.bid_recommendation,
                "bid_release": "NOT_AVAILABLE: N6 is internal commercial review only; at most an internal, nonbinding "
                               "proposal package is produced (GET /v1/n6/projects/{pid}/bid-package) and nothing is "
                               "submitted to any portal"}

    def consumption(self, tenant: str, project_id: str) -> Optional[dict]:
        a = self._latest(tenant, project_id)
        if a is None:
            return None
        reasons = self.live_reasons(tenant, a)
        return {"assessment_id": a.assessment_id, "cost_basis": a.cost_basis, "status": a.status,
                "live_status": "REASSESSMENT_REQUIRED" if reasons else a.status, "reasons": reasons}

    def on_finance_event(self, tenant: str, project_id: str, event_name: str, detail: dict) -> None:
        if self._latest(tenant, project_id) is None:
            return
        with self.db.session() as s:
            self._event(s, tenant, project_id, "REASSESSMENT_REQUIRED", f"svc-n6@{tenant}", trigger=event_name,
                        **{k: str(v) for k, v in detail.items()})


__all__ = ["CommercialService", "CommercialTermsRequest", "CommercialAssessRequest", "N6CommercialAssessment",
           "N6Terms", "N6_COMMERCIAL_SCHEMAS", "N6_COMMERCIAL_TABLES", "NONBINDING_COMMERCIAL_LABEL", "assessment_hash"]
