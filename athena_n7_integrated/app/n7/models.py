"""N7 contracts (Pydantic v2) → ``schemas/n7_*.schema.json`` (JSON Schema 2020-12).

All money is ``Decimal`` (serialised as a string). Every case is internal and nonbinding; funding is
always SIMULATED: N7 has no bank, ERP, tax or lender integration.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..models import NONBINDING_FINANCE_LABEL, SIMULATED_FUNDING_LABEL, FinanceState

_ID = r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$"
_SHA = r"^[0-9a-f]{64}$"
_CCY = r"^[A-Z]{3}$"
Outcome = Literal["BLOCK", "REWORK", "INFO"]
SourceNode = Literal["N2", "N3", "N4", "N5", "N6", "N7", "INTERNAL"]
DEVELOPMENT_CATEGORIES = ("NRE_DESIGN", "NRE_TOOLING", "ENGINEERING_LABOR", "VALIDATION_TESTING", "CERTIFICATION")
ALLOWANCE_CATEGORIES = ("WARRANTY_ALLOWANCE", "FINANCING_ALLOWANCE")
ADDITIONAL_CATEGORIES = ("OTHER_ADDITIONAL", "FREIGHT_EXTRA", "CUSTOMS_BROKERAGE", "PROGRAM_MANAGEMENT")
CostCategory = Literal["NRE_DESIGN", "NRE_TOOLING", "ENGINEERING_LABOR", "VALIDATION_TESTING", "CERTIFICATION",
                       "WARRANTY_ALLOWANCE", "FINANCING_ALLOWANCE", "OTHER_ADDITIONAL", "FREIGHT_EXTRA",
                       "CUSTOMS_BROKERAGE", "PROGRAM_MANAGEMENT"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ----------------------------------------------------------------------------------------------
# inputs
# ----------------------------------------------------------------------------------------------
class Evidence(_Strict):
    kind: Literal["N0_ARTIFACT", "DOCUMENT_SHA256", "N5_QUOTE", "INTERNAL_ESTIMATE"]
    ref: str = Field(min_length=3, description="ARTIFACT_ID@REVISION, a document name, a quote id …")
    sha256: Optional[str] = Field(default=None, pattern=_SHA)
    note: Optional[str] = None


class IncrementalCost(_Strict):
    """One separately evidenced cost entry: NRE / engineering (N3 / N4), warranty or financing
    allowance, or another added cost. Never merged with other categories."""
    model_config = ConfigDict(extra="forbid", title="N7IncrementalCost")
    cost_id: str = Field(pattern=_ID)
    category: CostCategory
    amount: Decimal = Field(gt=0)
    currency: str = Field(pattern=_CCY)
    source_node: SourceNode
    description: str = Field(min_length=3)
    evidence: list[Evidence] = Field(min_length=1)


class ManufacturingCost(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7ManufacturingCost")
    cost_id: str = Field(pattern=_ID)
    category: Literal["EMS_ASSEMBLY", "TESTING", "FREIGHT", "PACKAGING", "OTHER"]
    basis: Literal["PER_UNIT", "LOT"]
    unit_amount: Decimal = Field(gt=0)
    quantity: int = Field(ge=1)
    total: Decimal = Field(gt=0)
    currency: str = Field(pattern=_CCY)
    source_node: SourceNode = "N5"
    description: str = Field(min_length=3)
    evidence: list[Evidence] = Field(min_length=1)


class CashMovement(_Strict):
    """A dated receipt (IN, from the N6 customer schedule) or payment (OUT, supplier / project)."""
    model_config = ConfigDict(extra="forbid", title="N7CashMovement")
    movement_id: str = Field(pattern=_ID)
    direction: Literal["IN", "OUT"]
    date: date
    amount: Decimal = Field(gt=0)
    currency: str = Field(pattern=_CCY)
    cost_ref: Optional[str] = Field(default=None, description="OUT: MATERIAL or the cost_id this pays")
    counterparty: Optional[str] = None
    milestone: Optional[str] = None
    description: Optional[str] = None


class Funding(_Strict):
    opening_cash: Decimal = Field(ge=0)
    minimum_cash_buffer: Decimal = Field(ge=0)
    as_of: date
    currency: str = Field(pattern=_CCY)
    basis: Literal["SIMULATED", "BANK_CONFIRMED"] = "SIMULATED"
    bank_verified: bool = False
    note: Optional[str] = None


class StressAddedCost(_Strict):
    cost_id: str = Field(pattern=_ID)
    amount: Decimal = Field(gt=0)
    date: date
    description: str = Field(min_length=3)


class StressAssumptions(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7StressAssumptions")
    material_escalation_pct: Decimal = Field(ge=0, le=500)
    non_material_escalation_pct: Decimal = Field(ge=0, le=500)
    customer_delay_days: int = Field(ge=0, le=365)
    added_costs: list[StressAddedCost] = Field(default_factory=list)


class ArtifactRef(_Strict):
    artifact_id: str
    revision: str


class TermsRef(_Strict):
    terms_id: str
    version: int = Field(ge=1)


class FinanceCaseRequest(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7FinanceCase")
    case_ref: str = Field(pattern=_ID)
    prd_id: str = Field(pattern=_ID)
    sourcing_handoff: ArtifactRef = Field(description="the N5 SOURCING_HANDOFF released to N7")
    n6_terms: TermsRef = Field(description="the N6 customer price and payment schedule")
    release_source_id: str = Field(description="SourceRecord permitting COMMERCIAL for the N6 dossier")
    development_costs: list[IncrementalCost] = Field(default_factory=list)
    manufacturing_costs: list[ManufacturingCost] = Field(default_factory=list)
    allowances: list[IncrementalCost] = Field(default_factory=list, description="warranty / financing, separately")
    additional_costs: list[IncrementalCost] = Field(default_factory=list)
    contingency_rate: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("0.5"))
    target_margin: Optional[Decimal] = Field(default=None, ge=0, lt=Decimal("0.95"))
    supplier_payments: list[CashMovement] = Field(min_length=1)
    funding: Funding
    stress: StressAssumptions
    synthetic: bool = Field(default=False, description="explicitly labelled synthetic / demo draft")
    notes: Optional[str] = None


class FinanceReviewRequest(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7FinanceReview")
    assessment_sha256: str = Field(pattern=_SHA)
    decision: Literal["APPROVED", "REJECTED"]
    reason: str = Field(min_length=5)


class FeedbackRequest(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7Feedback")
    assessment_sha256: str = Field(pattern=_SHA)
    kind: Literal["CORRECTION", "NOTE"]
    field: str = Field(min_length=1, description="dotted path of the corrected figure, e.g. cost.contingency")
    original_value: Optional[str] = None
    corrected_value: Optional[str] = None
    reason: str = Field(min_length=5)


# ----------------------------------------------------------------------------------------------
# records
# ----------------------------------------------------------------------------------------------
class N7Finding(_Strict):
    code: str
    outcome: Outcome
    stage: Literal["N7.1", "N7.2", "N7.3", "N7.4", "N7.5"]
    message: str


class DailyCash(_Strict):
    date: date
    inflow: Decimal
    outflow: Decimal
    net: Decimal
    balance: Decimal


class N7Assessment(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7Assessment")
    schema_version: Literal["N7Assessment.v1"] = "N7Assessment.v1"
    assessment_id: str
    tenant_id: str
    project_id: str
    case_id: str
    case_ref: str
    case_sha256: str
    pinned: dict[str, Any]
    state: FinanceState
    cost: dict[str, Any]
    cash: dict[str, Any]
    stress: dict[str, Any]
    findings: list[N7Finding]
    synthetic_draft: bool
    nonbinding_scope: str = NONBINDING_FINANCE_LABEL
    funding_label: str = SIMULATED_FUNDING_LABEL
    engine_version: str
    created_by: str
    created_at: datetime
    assessment_sha256: Optional[str] = None


class N7Review(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7Review")
    review_id: str
    tenant_id: str
    project_id: str
    assessment_id: str
    assessment_sha256: str
    reviewer: str
    decision: Literal["APPROVED", "REJECTED"]
    reason: str
    approval_event_id: str
    reviewed_at: datetime
    dossier: Optional[dict[str, Any]] = None


class N7Dossier(_Strict):
    model_config = ConfigDict(extra="forbid", title="N7Dossier")
    dossier_id: str
    tenant_id: str
    project_id: str
    assessment_id: str
    review_id: str
    artifact_id: str
    revision: Optional[str] = None
    status: Literal["RELEASED", "REFUSED"]
    n0_decision: Optional[str] = None
    violated_codes: list[str] = Field(default_factory=list)
    manifest_id: Optional[str] = None
    payload_sha256: Optional[str] = None
    payload: dict[str, Any]
    released_by: str
    released_at: datetime
    reason: str


class N7FeedbackRecord(FeedbackRequest):
    model_config = ConfigDict(extra="forbid", title="N7FeedbackRecord")
    feedback_id: str
    tenant_id: str
    project_id: str
    assessment_id: str
    author: str
    recorded_at: datetime
    applied: Literal[False] = Field(default=False, description="feedback never alters a stored assessment")


N7_SCHEMAS: dict[str, type[BaseModel]] = {
    "n7_cash_movement": CashMovement, "n7_finance_case": FinanceCaseRequest, "n7_finance_review": FinanceReviewRequest,
    "n7_incremental_cost": IncrementalCost, "n7_feedback": FeedbackRequest, "n7_stress_assumptions": StressAssumptions,
}
N7_EXTRA_SCHEMAS: dict[str, type[BaseModel]] = {
    "n7_manufacturing_cost": ManufacturingCost, "n7_assessment": N7Assessment, "n7_review": N7Review,
    "n7_dossier": N7Dossier, "n7_feedback_record": N7FeedbackRecord,
}
assert len(N7_SCHEMAS) == 6
