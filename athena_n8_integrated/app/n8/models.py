"""N8 contracts (Pydantic v2) → ``schemas/n8_*.schema.json`` (JSON Schema 2020-12).

Every record carries ``data_origin`` (SYNTHETIC or PRODUCTION): synthetic demonstration data and
verified production evidence are never mixed in one cohort, batch, assessment or feedback package.
Amounts and readings are ``Decimal`` (serialised as strings). Nothing here is a failure rate, a
reliability prediction, a remaining-useful-life estimate or an engineering qualification.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..models import (PROPOSAL_ONLY_LABEL, SYNTHETIC_LIFECYCLE_LABEL, DataOrigin, DiagnosticStatus, FeedbackTarget,
                      LifecycleState)

_ID = r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$"
_SHA = r"^[0-9a-f]{64}$"
_PARAM = r"^[a-z][a-z0-9_]{1,79}$"
_CCY = r"^[A-Z]{3}$"
Outcome = Literal["BLOCK", "REWORK", "INFO"]
Stage = Literal["N8.1", "N8.2", "N8.3", "N8.4", "N8.5", "N8.6"]
FailureLabel = Literal["NO_OUTPUT", "OUTPUT_VOLTAGE_OUT_OF_SPEC", "OVERHEATING", "INTERMITTENT_SHUTDOWN",
                       "AUDIBLE_NOISE", "PHYSICAL_DAMAGE", "OTHER"]
GATEWAY_NOTE = ("N0 gateway PASS means the data met N0's quality and policy rules. It is not engineering "
                "qualification, field reliability validation or a failure-rate estimate.")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArtifactRef(_Strict):
    artifact_id: str
    revision: str


# ----------------------------------------------------------------------------------------------
# N8.1 genealogy
# ----------------------------------------------------------------------------------------------
class ComponentLot(_Strict):
    """One component population fitted to a unit, traceable to its BOM line, MPN, lot and supplier."""
    model_config = ConfigDict(extra="forbid", title="ComponentLot")
    line: Optional[int] = Field(default=None, ge=1, description="N3 BOM line number")
    ref_des: Optional[str] = None
    mpn: str = Field(min_length=2)
    manufacturer: Optional[str] = None
    lot_code: str = Field(min_length=1)
    date_code: Optional[str] = None
    supplier_id: str = Field(min_length=2)
    quantity: int = Field(default=1, ge=1)


class ManufacturingRecord(_Strict):
    build_record_id: str = Field(pattern=_ID)
    ems_supplier_id: str = Field(min_length=2)
    build_record_sha256: str = Field(pattern=_SHA)
    station: Optional[str] = None
    built_at: datetime


class UnitGenealogy(_Strict):
    model_config = ConfigDict(extra="forbid", title="UnitGenealogy")
    serial: str = Field(pattern=_ID)
    build_lot: str = Field(min_length=1)
    design_revision: str = Field(min_length=1)
    manufacturing: ManufacturingRecord
    components: list[ComponentLot] = Field(min_length=1)
    test_refs: list[ArtifactRef] = Field(default_factory=list, description="N4 VERIFICATION_RELEASE artifacts")


class TelemetryThreshold(_Strict):
    quantity: str = Field(pattern=_PARAM, description="e.g. output_voltage_v")
    unit: str
    low: Optional[Decimal] = None
    high: Optional[Decimal] = None
    requirement_ref: Optional[str] = Field(default=None, description="N2 PRD requirement id the limit comes from")


class CohortCreate(_Strict):
    model_config = ConfigDict(extra="forbid", title="CohortCreate")
    cohort_ref: str = Field(pattern=_ID)
    prd_id: str = Field(pattern=_ID)
    bom: ArtifactRef = Field(description="the N3 BOM_RELEASE the units were built to")
    sourcing: Optional[ArtifactRef] = Field(default=None, description="N5 SOURCING_HANDOFF for supplier traceability")
    data_origin: DataOrigin
    source_id: str = Field(description="N0 source (permitted LIFECYCLE) for this cohort's imports")
    feedback_source_id: str = Field(description="N0 source permitting CLOSED_LOOP_FEEDBACK for proposals")
    currency: str = Field(default="INR", pattern=_CCY)
    units: list[UnitGenealogy] = Field(min_length=1, max_length=10_000)
    thresholds: list[TelemetryThreshold] = Field(default_factory=list)
    notes: Optional[str] = None


# ----------------------------------------------------------------------------------------------
# N8.2 telemetry
# ----------------------------------------------------------------------------------------------
class TelemetryProvenance(_Strict):
    collector_id: str = Field(min_length=2)
    gateway_id: Optional[str] = None
    firmware: Optional[str] = None
    source_file_sha256: str = Field(pattern=_SHA)


class TelemetryObservation(_Strict):
    model_config = ConfigDict(extra="forbid", title="TelemetryObservation")
    observation_id: str = Field(pattern=_ID)
    serial: str = Field(pattern=_ID)
    sensor_id: str = Field(min_length=1)
    quantity: str = Field(pattern=_PARAM)
    value: Decimal
    unit: str = Field(min_length=1)
    timestamp: datetime
    operating_hours: Optional[Decimal] = Field(default=None, ge=0)


class TelemetryBatch(_Strict):
    model_config = ConfigDict(extra="forbid", title="TelemetryBatch")
    batch_ref: str = Field(pattern=_ID)
    cohort_id: str
    data_origin: DataOrigin
    transport: Literal["FILE_IMPORT", "MQTT", "OPC_UA", "MES_STREAM"] = "FILE_IMPORT"
    provenance: TelemetryProvenance
    received_at: datetime
    observations: list[TelemetryObservation] = Field(min_length=1, max_length=50_000)


# ----------------------------------------------------------------------------------------------
# N8.3 warranty / RMA
# ----------------------------------------------------------------------------------------------
class WarrantySource(_Strict):
    service_partner_id: str = Field(min_length=2)
    source_file_sha256: str = Field(pattern=_SHA)


class WarrantyCase(_Strict):
    model_config = ConfigDict(extra="forbid", title="WarrantyCase")
    case_id: str = Field(pattern=_ID)
    serial: str = Field(pattern=_ID)
    claim_date: date
    failure_label: FailureLabel
    symptom: str = Field(min_length=3)
    operating_hours: Decimal = Field(ge=0)
    diagnostic_status: DiagnosticStatus
    diagnostic_evidence: list[str] = Field(default_factory=list, description="report ids / file SHA-256s")
    service_cost: Decimal = Field(ge=0)
    currency: str = Field(pattern=_CCY)


class WarrantyBatch(_Strict):
    model_config = ConfigDict(extra="forbid", title="WarrantyBatch")
    batch_ref: str = Field(pattern=_ID)
    cohort_id: str
    data_origin: DataOrigin
    source: WarrantySource
    received_at: datetime
    cases: list[WarrantyCase] = Field(min_length=1, max_length=10_000)


# ----------------------------------------------------------------------------------------------
# N8.6 review, human feedback and the untrusted AI boundary
# ----------------------------------------------------------------------------------------------
class N8Review(_Strict):
    model_config = ConfigDict(extra="forbid", title="N8Review")
    assessment_sha256: str = Field(pattern=_SHA)
    decision: Literal["APPROVED", "REJECTED"]
    reason: str = Field(min_length=5)


class N8Feedback(_Strict):
    """Human CAPA / engineering recommendation, validated against project evidence and reviewed before
    it travels upstream (proposal-only)."""
    model_config = ConfigDict(extra="forbid", title="N8Feedback")
    assessment_sha256: str = Field(pattern=_SHA)
    kind: Literal["CAPA", "ENGINEERING_RECOMMENDATION", "TEST_RECOMMENDATION", "SUPPLIER_RECOMMENDATION",
                  "COST_REVIEW", "NOTE"]
    target_node: FeedbackTarget
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=5, max_length=4000)
    evidence_refs: list[str] = Field(min_length=1, max_length=200)


class AIProposal(_Strict):
    model_config = ConfigDict(extra="forbid", title="AIProposal")
    proposal_id: str = Field(pattern=_ID)
    target_node: str = Field(max_length=8)
    kind: str = Field(max_length=64)
    hypothesis: str = Field(min_length=3, max_length=2000)
    cited_evidence: list[str] = Field(default_factory=list, max_length=100)
    recommended_action: str = Field(min_length=3, max_length=2000)
    confidence: Optional[float] = Field(default=None, ge=0, le=1)


class ProposalGenerator(_Strict):
    kind: Literal["LLM", "SLM", "RULE_ENGINE", "HUMAN_DRAFT", "UNKNOWN"]
    model_id: Optional[str] = None
    prompt_sha256: Optional[str] = Field(default=None, pattern=_SHA)


class UntrustedProposalBatch(_Strict):
    model_config = ConfigDict(extra="forbid", title="UntrustedProposalBatch")
    batch_id: str = Field(pattern=_ID)
    generator: ProposalGenerator
    assessment_sha256: Optional[str] = Field(default=None, pattern=_SHA)
    proposals: list[AIProposal] = Field(min_length=1, max_length=200)


# ----------------------------------------------------------------------------------------------
# records
# ----------------------------------------------------------------------------------------------
class N8Finding(_Strict):
    code: str
    outcome: Outcome
    stage: Stage
    message: str
    refs: list[str] = Field(default_factory=list)


class N8Cohort(_Strict):
    model_config = ConfigDict(extra="forbid", title="N8CohortRecord")
    cohort_id: str
    tenant_id: str
    project_id: str
    cohort_sha256: str
    request: dict[str, Any]
    bom_ref: str
    bom_design_revision: Optional[str]
    sourcing_ref: Optional[str]
    population: int
    data_origin: DataOrigin
    data_label: Optional[str]
    created_by: str
    created_at: datetime


class N8ImportBatch(_Strict):
    model_config = ConfigDict(extra="forbid", title="N8ImportBatchRecord")
    batch_id: str
    tenant_id: str
    project_id: str
    cohort_id: str
    kind: Literal["TELEMETRY", "WARRANTY"]
    batch_ref: str
    data_origin: DataOrigin
    source_file_sha256: str
    received_at: datetime
    records: list[dict[str, Any]]
    accepted: int
    rejected: int
    rejection_counts: dict[str, int]
    n0: Optional[dict[str, Any]] = None
    status: Literal["ACCEPTED", "PARTIALLY_ACCEPTED", "REFUSED"]
    imported_by: str
    imported_at: datetime


class N8Assessment(_Strict):
    model_config = ConfigDict(extra="forbid", title="N8AssessmentRecord")
    assessment_id: str
    tenant_id: str
    project_id: str
    cohort_id: str
    pinned: dict[str, Any]
    state: LifecycleState
    genealogy: dict[str, Any]
    telemetry: dict[str, Any]
    warranty: dict[str, Any]
    cohort_analysis: dict[str, Any]
    n7_context: dict[str, Any]
    findings: list[N8Finding]
    proposals: list[dict[str, Any]]
    data_origin: DataOrigin
    data_label: Optional[str]
    engineering_qualification: Literal["NOT_ASSESSED"] = "NOT_ASSESSED"
    gateway_note: str = GATEWAY_NOTE
    proposal_scope: str = PROPOSAL_ONLY_LABEL
    engine_version: str
    created_by: str
    created_at: datetime
    assessment_sha256: Optional[str] = None


class N8ReviewRecord(N8Review):
    model_config = ConfigDict(extra="forbid", title="N8ReviewRecord")
    review_id: str
    tenant_id: str
    project_id: str
    assessment_id: str
    reviewer: str
    approval_event_id: str
    packages: list[dict[str, Any]] = Field(default_factory=list)
    reviewed_at: datetime


class N8FeedbackRecord(N8Feedback):
    model_config = ConfigDict(extra="forbid", title="N8FeedbackRecord")
    feedback_id: str
    tenant_id: str
    project_id: str
    assessment_id: str
    author: str
    evidence_resolution: dict[str, bool]
    status: Literal["VALIDATED_PENDING_REVIEW", "REJECTED_EVIDENCE_UNRESOLVED"]
    proposal_only: Literal[True] = True
    recorded_at: datetime


N8_SCHEMAS: dict[str, type[BaseModel]] = {
    "n8_cohort_create": CohortCreate, "n8_unit_genealogy": UnitGenealogy, "n8_component_lot": ComponentLot,
    "n8_telemetry_batch": TelemetryBatch, "n8_telemetry_observation": TelemetryObservation,
    "n8_warranty_batch": WarrantyBatch, "n8_warranty_case": WarrantyCase, "n8_review": N8Review,
    "n8_feedback": N8Feedback, "n8_ai_proposal": AIProposal, "n8_untrusted_proposal_batch": UntrustedProposalBatch,
}
N8_RECORD_SCHEMAS: dict[str, type[BaseModel]] = {
    "n8_cohort_record": N8Cohort, "n8_import_batch_record": N8ImportBatch, "n8_assessment_record": N8Assessment,
    "n8_review_record": N8ReviewRecord, "n8_feedback_record": N8FeedbackRecord,
}
assert len(N8_SCHEMAS) == 11
__all__ = ["N8_SCHEMAS", "N8_RECORD_SCHEMAS", "SYNTHETIC_LIFECYCLE_LABEL", "PROPOSAL_ONLY_LABEL", "GATEWAY_NOTE"]
