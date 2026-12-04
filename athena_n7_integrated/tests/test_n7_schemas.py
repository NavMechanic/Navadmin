"""N7 JSON schemas (the six required contracts plus the record schemas), the N6 commercial schemas and the
regenerated combined N0–N7 OpenAPI document."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app import schema_export
from app.n7.models import N7_SCHEMAS, CashMovement, FinanceCaseRequest
from conftest import ROOT

SCHEMAS = ROOT / "schemas"
REQUIRED = {"n7_cash_movement", "n7_finance_case", "n7_finance_review", "n7_incremental_cost", "n7_feedback",
            "n7_stress_assumptions"}


def test_the_six_required_n7_schemas_exist():
    assert set(N7_SCHEMAS) == REQUIRED
    for name in REQUIRED:
        doc = json.loads((SCHEMAS / f"{name}.schema.json").read_text())
        assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert doc["$id"] == f"urn:athena:schema:{name}" and doc["additionalProperties"] is False


def test_record_and_n6_schemas_exist():
    for name in ("n7_assessment", "n7_review", "n7_dossier", "n7_feedback_record", "n7_manufacturing_cost",
                 "n6_commercial_terms", "n6_commercial_assessment", "n6_terms_record",
                 "n6_commercial_assess_request", "payloads/FinanceDossierPayload.v1"):
        assert (SCHEMAS / f"{name}.schema.json").exists(), name


def test_committed_schemas_have_not_drifted():
    assert schema_export.main(["--check"]) == 0


def test_combined_openapi_covers_n0_to_n7():
    spec = json.loads((SCHEMAS / schema_export.OPENAPI_FILE).read_text())
    assert schema_export.OPENAPI_FILE == "N0_N1_N2_N3_N4_N5_N6_N7_OpenAPI.json"
    paths = set(spec["paths"])
    for ep in ("analyze", "assessment", "preview", "review", "report", "handoff", "feedback"):
        assert f"/v1/n7/projects/{{pid}}/{ep}" in paths, ep
    assert "/v1/n7/health" in paths and "/v1/n6/terms" in paths and "/v1/n6/projects/{pid}/assess" in paths
    for prefix in ("/v1/gateway", "/v1/n1", "/v1/n2", "/v1/n3", "/v1/n4", "/v1/n5", "/v1/n8"):
        assert any(p.startswith(prefix) for p in paths), prefix
    assert "/mvp" not in paths


def test_case_schema_rejects_unknown_fields_and_keeps_decimals_exact():
    case = json.loads((SCHEMAS / "n7_finance_case.schema.json").read_text())
    assert {"funding", "stress", "supplier_payments", "allowances"} <= set(case["properties"])
    with pytest.raises(ValidationError):
        CashMovement.model_validate({"movement_id": "M", "direction": "OUT", "date": "2027-01-01", "amount": "1",
                                     "currency": "INR", "extra": True})
    m = CashMovement.model_validate({"movement_id": "M", "direction": "OUT", "date": "2027-01-01",
                                     "amount": "0.10", "currency": "INR"})
    assert m.amount == Decimal("0.10") and m.model_dump(mode="json")["amount"] == "0.10"
    with pytest.raises(ValidationError):
        FinanceCaseRequest.model_validate({"case_ref": "x"})
