"""N7 finance tables on the shared N0 ``Base``. Every table is append-only (database triggers): a new
case, assessment, review, dossier release, feedback note or status event is a new row, never an update.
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


class N7CaseRow(_Rec, Base):
    __tablename__ = "n7_cases"
    case_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    case_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (Index("ix_n7_case_project", "tenant_id", "project_id"),)


class N7AssessmentRow(_Rec, Base):
    __tablename__ = "n7_assessments"
    assessment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    assessment_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    __table_args__ = (Index("ix_n7_assessment_project", "tenant_id", "project_id"),)


class N7ReviewRow(_Rec, Base):
    __tablename__ = "n7_reviews"
    review_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class N7DossierRow(_Rec, Base):
    __tablename__ = "n7_dossiers"
    dossier_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class N7FeedbackRow(_Rec, Base):
    __tablename__ = "n7_feedback"
    feedback_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class N7FinanceEventRow(_Rec, Base):
    __tablename__ = "n7_finance_events"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    subject: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)


N7_FINANCE_TABLES = ("n7_assessments", "n7_cases", "n7_dossiers", "n7_feedback", "n7_finance_events", "n7_reviews")

for _name in N7_FINANCE_TABLES:
    _table = Base.metadata.tables[_name]
    for _dialect in ("postgresql", "sqlite"):
        for _stmt in append_only_ddl(_name, _dialect):
            event.listen(_table, "after_create", DDL(_stmt).execute_if(dialect=_dialect))
