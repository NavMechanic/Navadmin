"""N6 v2 tender contracts (Pydantic v2) → ``schemas/n6/<Name>.schema.json`` (JSON Schema 2020-12).

Everything here is SYNTHETIC by contract: ``data_origin`` only admits ``SYNTHETIC``, eligibility
declarations and clause claims carry ``synthetic: true``, and no field can name a live portal
connection. Amounts are ``Decimal`` (strings in JSON). Nothing is a bid, quotation, contract,
purchase authorisation or bank instrument.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..models import NONBINDING_PROPOSAL_LABEL, SYNTHETIC_TENDER_LABEL, BidRecommendation

_ID = r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$"
_SHA = r"^[0-9a-f]{64}$"
_CCY = r"^[A-Z]{3}$"
ClauseCategory = Literal["ELIGIBILITY", "TECHNICAL", "COMMERCIAL", "LEGAL", "DELIVERY"]
DocumentKind = Literal["EMD_DECLARATION", "PERFORMANCE_SECURITY_DECLARATION", "TECHNICAL_COMPLIANCE_SHEET",
                       "PRICE_SCHEDULE", "EXPERIENCE_CERTIFICATE", "TURNOVER_DECLARATION", "OEM_AUTHORIZATION",
                       "TEST_REPORT", "OTHER"]
NO_PORTAL_NOTE = ("No GeM / CPPP / portal connection: tenders are synthetic files; eligibility is a synthetic "
                  "declaration and is never officially verified; nothing is submitted externally.")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ----------------------------------------------------------------------------------------------
# N6.1 intake and amendments
# ----------------------------------------------------------------------------------------------
class TenderClause(_Strict):
    """One tender clause: mandatory or preferred, owned by a named internal reviewer."""
    model_config = ConfigDict(extra="forbid", title="TenderClause")
    clause_id: str = Field(pattern=_ID)
    category: ClauseCategory
    requirement: Literal["MANDATORY", "PREFERRED"]
    text: str = Field(min_length=3, max_length=2000)
    reviewer_owner: str = Field(min_length=2, description="principal id who verifies the claimed evidence")
    evidence_required: list[str] = Field(default_factory=list, description="required document ids for this clause")
    upstream_ref: Optional[str] = Field(default=None, description="N0 artifact ID@REV, optionally #REQ-ID for an "
                                                                  "N2 PRD requirement")


class RequiredDocument(_Strict):
    model_config = ConfigDict(extra="forbid", title="RequiredDocument")
    doc_id: str = Field(pattern=_ID)
    title: str = Field(min_length=3)
    kind: DocumentKind
    mandatory: bool = True
    linked_clauses: list[str] = Field(default_factory=list)


class TenderSource(_Strict):
    source_id: str = Field(description="N0 source (data_origin SYNTHETIC, permitted COMMERCIAL)")
    document_sha256: str = Field(pattern=_SHA, description="SHA-256 of the synthetic tender document")
    portal_reference: Optional[str] = Field(default=None, description="free-text label only; never dereferenced")
    portal_connection: Literal["NONE"] = "NONE"


class TenderIntake(_Strict):
    model_config = ConfigDict(extra="forbid", title="TenderIntake")
    tender_id: str = Field(pattern=_ID)
    title: str = Field(min_length=3)
    buyer_ref: str = Field(min_length=2, description="pseudonymous synthetic buyer reference")
    data_origin: Literal["SYNTHETIC"] = "SYNTHETIC"
    source: TenderSource
    opportunity_ref: Optional[str] = Field(default=None, description="N1 opportunity: N0 artifact ID@REV")
    terms_id: str = Field(pattern=_ID, description="the N6 customer terms this tender is priced on")
    quantity: int = Field(ge=1)
    currency: str = Field(default="INR", pattern=_CCY)
    bid_due_at: datetime
    prep_buffer_days: int = Field(default=3, ge=0, le=90, description="internal deadline = due − buffer")
    performance_security_pct: Decimal = Field(default=Decimal("5"), ge=0, le=30)
    emd_amount: Decimal = Field(default=Decimal("0"), ge=0)
    clauses: list[TenderClause] = Field(min_length=1, max_length=500)
    required_documents: list[RequiredDocument] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _unique(self) -> "TenderIntake":
        ids = [c.clause_id for c in self.clauses]
        docs = [d.doc_id for d in self.required_documents]
        if len(set(ids)) != len(ids) or len(set(docs)) != len(docs):
            raise ValueError("clause ids and document ids must be unique")
        return self


class AmendmentChange(_Strict):
    op: Literal["ADD_CLAUSE", "MODIFY_CLAUSE", "REMOVE_CLAUSE", "ADD_DOCUMENT", "REMOVE_DOCUMENT", "EXTEND_DEADLINE",
                "CHANGE_SECURITY"]
    clause: Optional[TenderClause] = None
    clause_id: Optional[str] = None
    document: Optional[RequiredDocument] = None
    doc_id: Optional[str] = None
    bid_due_at: Optional[datetime] = None
    performance_security_pct: Optional[Decimal] = Field(default=None, ge=0, le=30)
    emd_amount: Optional[Decimal] = Field(default=None, ge=0)


class AmendmentEntry(_Strict):
    """A numbered corrigendum against an exact tender revision (``base_revision_sha256``)."""
    model_config = ConfigDict(extra="forbid", title="AmendmentEntry")
    amendment_no: int = Field(ge=1)
    base_revision_sha256: str = Field(pattern=_SHA)
    issued_at: datetime
    summary: str = Field(min_length=3)
    source_document_sha256: str = Field(pattern=_SHA)
    changes: list[AmendmentChange] = Field(min_length=1, max_length=100)


# ----------------------------------------------------------------------------------------------
# N6.2 / N6.3 compliance evidence
# ----------------------------------------------------------------------------------------------
class ClauseClaim(_Strict):
    clause_id: str
    position: Literal["COMPLIES", "PARTIAL", "DOES_NOT_COMPLY"]
    evidence_refs: list[str] = Field(default_factory=list, description="N0 artifact ID@REV or DOC:<doc_id>")
    declaration: Optional[str] = Field(default=None, description="synthetic eligibility declaration text")
    synthetic: Literal[True] = True


class ClauseCheck(_Strict):
    clause_id: str
    verified: bool
    note: str = Field(min_length=3)


class DocumentStatusUpdate(_Strict):
    doc_id: str
    status: Literal["PREPARED", "PENDING", "NOT_APPLICABLE"]
    file_sha256: Optional[str] = Field(default=None, pattern=_SHA)
    synthetic: Literal[True] = True

    @model_validator(mode="after")
    def _hash(self) -> "DocumentStatusUpdate":
        if self.status == "PREPARED" and not self.file_sha256:
            raise ValueError("a PREPARED document needs file_sha256")
        return self


class EvidenceSubmission(_Strict):
    model_config = ConfigDict(extra="forbid", title="N6EvidenceSubmission")
    tender_revision_sha256: str = Field(pattern=_SHA, description="hash lock: the current tender revision")
    claims: list[ClauseClaim] = Field(default_factory=list)
    checks: list[ClauseCheck] = Field(default_factory=list)
    documents: list[DocumentStatusUpdate] = Field(default_factory=list)


# ----------------------------------------------------------------------------------------------
# N6.5 pricing sensitivity (non-mutating)
# ----------------------------------------------------------------------------------------------
class PriceSensitivityScenario(_Strict):
    model_config = ConfigDict(extra="forbid", title="PriceSensitivityScenario")
    scenario_id: str = Field(pattern=_ID)
    label: str = Field(min_length=2)
    price_discount_pct: Decimal = Field(default=Decimal("0"), ge=0, le=90)
    cost_increase_pct: Decimal = Field(default=Decimal("0"), ge=0, le=200)
    additional_security_pct: Decimal = Field(default=Decimal("0"), ge=0, le=50,
                                             description="extra performance security, percentage points")


class PriceSensitivityRequest(_Strict):
    model_config = ConfigDict(extra="forbid", title="PriceSensitivityRequest")
    assessment_sha256: Optional[str] = Field(default=None, pattern=_SHA, description="lock to this assessment")
    scenarios: list[PriceSensitivityScenario] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def _unique(self) -> "PriceSensitivityRequest":
        ids = [s.scenario_id for s in self.scenarios]
        if len(set(ids)) != len(ids):
            raise ValueError("scenario ids must be unique")
        return self


# ----------------------------------------------------------------------------------------------
# N6.6 review
# ----------------------------------------------------------------------------------------------
class N6TenderReview(_Strict):
    model_config = ConfigDict(extra="forbid", title="N6TenderReview")
    assessment_sha256: str = Field(pattern=_SHA)
    tender_revision_sha256: str = Field(pattern=_SHA)
    decision: Literal["APPROVED", "REJECTED"]
    reason: str = Field(min_length=5)


class N6TenderReviewRecord(N6TenderReview):
    model_config = ConfigDict(extra="forbid", title="N6TenderReviewRecord")
    review_id: str
    tenant_id: str
    project_id: str
    tender_id: str
    assessment_id: str
    reviewer: str
    approval_event_id: str
    package: Optional[dict[str, Any]] = None
    approvals_synthetic: Literal[True] = True
    reviewed_at: datetime


class TenderRevisionRecord(_Strict):
    model_config = ConfigDict(extra="forbid", title="N6TenderRevision")
    tenant_id: str
    project_id: str
    tender_id: str
    revision: int
    intake: dict[str, Any]
    clause_changed_in: dict[str, int]
    amendments: list[dict[str, Any]]
    data_label: str = SYNTHETIC_TENDER_LABEL
    recorded_by: str
    recorded_at: datetime
    revision_sha256: str


N6_V2_SCHEMAS: dict[str, type[BaseModel]] = {
    "TenderIntake": TenderIntake, "TenderClause": TenderClause, "RequiredDocument": RequiredDocument,
    "AmendmentEntry": AmendmentEntry, "PriceSensitivityRequest": PriceSensitivityRequest,
    "PriceSensitivityScenario": PriceSensitivityScenario, "N6EvidenceSubmission": EvidenceSubmission,
    "N6TenderReview": N6TenderReview, "N6TenderReviewRecord": N6TenderReviewRecord,
    "N6TenderRevision": TenderRevisionRecord,
}
__all__ = ["N6_V2_SCHEMAS", "NONBINDING_PROPOSAL_LABEL", "SYNTHETIC_TENDER_LABEL", "BidRecommendation", "NO_PORTAL_NOTE"]
