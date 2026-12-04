"""N8 lifecycle tables on the shared N0 ``Base``. All append-only (database triggers): a new cohort,
import batch, assessment, review, feedback package, human feedback note, AI validation report or status
event is a new row, never an update. ``n8_cohort_units`` enforces one cohort per serial per tenant.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, String, event
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import DDL

from ..db import Base, JSONType, append_only_ddl
from ..models import utcnow


class _Rec:
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    record: Mapped[dict] = mapped_column(JSONType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class N8CohortRow(_Rec, Base):
    __tablename__ = "n8_cohorts"
    cohort_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    cohort_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    __table_args__ = (Index("ix_n8_cohort_project", "tenant_id", "project_id"),)


class N8CohortUnitRow(Base):
    __tablename__ = "n8_cohort_units"
    tenant_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    serial: Mapped[str] = mapped_column(String(128), primary_key=True)
    cohort_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class N8ImportBatchRow(_Rec, Base):
    __tablename__ = "n8_import_batches"
    batch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    cohort_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    source_file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)


class N8AssessmentRow(_Rec, Base):
    __tablename__ = "n8_assessments"
    assessment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    cohort_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    assessment_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    __table_args__ = (Index("ix_n8_assessment_project", "tenant_id", "project_id"),)


class N8ReviewRow(_Rec, Base):
    __tablename__ = "n8_reviews"
    review_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class N8FeedbackPackageRow(_Rec, Base):
    __tablename__ = "n8_feedback_packages"
    package_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(4), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class N8HumanFeedbackRow(_Rec, Base):
    __tablename__ = "n8_human_feedback"
    feedback_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class N8AiValidationRow(_Rec, Base):
    __tablename__ = "n8_ai_validations"
    validation_id: Mapped[str] = mapped_column(String(64), primary_key=True)


class N8LifecycleEventRow(_Rec, Base):
    __tablename__ = "n8_lifecycle_events"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    subject: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False)


N8_LIFECYCLE_TABLES = ("n8_ai_validations", "n8_assessments", "n8_cohort_units", "n8_cohorts",
                       "n8_feedback_packages", "n8_human_feedback", "n8_import_batches", "n8_lifecycle_events",
                       "n8_reviews")

for _name in N8_LIFECYCLE_TABLES:
    _table = Base.metadata.tables[_name]
    for _dialect in ("postgresql", "sqlite"):
        for _stmt in append_only_ddl(_name, _dialect):
            event.listen(_table, "after_create", DDL(_stmt).execute_if(dialect=_dialect))
