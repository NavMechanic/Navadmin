"""N0 lifecycle thread (N8): the TELEMETRY_BATCH quality gate (units, clocks, duplicates, provenance,
pinned serials, synthetic labelling, no live streams) and proposal-only LIFECYCLE_FEEDBACK to N2 / N3 /
N4 / N5 / N7 (recomputed counts, no qualification claims, synthetic kept separate)."""
from __future__ import annotations

import copy
from decimal import Decimal as D

import pytest

from app.models import PROPOSAL_ONLY_LABEL, SYNTHETIC_LIFECYCLE_LABEL
from app.rules import (canonical_json, cost_to_allowance_pct, observed_proportion_pct, sha256_hex,
                       threshold_deviation, to_canonical, unique_affected_units)
from app.units import UnitError
from conftest import codes
from test_design_artifacts import _art
from test_sourcing_artifacts import src  # noqa: F401  (fixture re-export)

SHA = "a" * 64
SERIALS = ["PSU-0001", "PSU-0002", "PSU-0003", "PSU-0004"]


# ----------------------------------------------------------------------------------------------
# shared helpers
# ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value, unit, want", [
    ("24.0", "V", ("24.0", "V", "voltage")), ("23950", "mV", ("23.950", "V", "voltage")),
    ("212", "degF", ("100", "degC", "temperature")), ("373.15", "K", ("100.00", "degC", "temperature")),
    ("1.5", "kW", ("1500.0", "W", "power"))])
def test_exact_decimal_unit_conversion(value, unit, want):
    v, u, dim = to_canonical(D(value), unit)
    assert (v, u, dim) == (D(want[0]), want[1], want[2])


def test_unknown_unit_raises():
    with pytest.raises(UnitError):
        to_canonical(D(1), "furlong")


def test_affected_units_proportion_and_cost_ratio():
    cases = [{"serial": "A", "diagnostic_status": "SIMULATED_CONFIRMED"},
             {"serial": "A", "diagnostic_status": "SIMULATED_CONFIRMED"},          # same unit, counted once
             {"serial": "B", "diagnostic_status": "NO_FAULT_FOUND"},
             {"serial": "C", "diagnostic_status": "UNDER_DIAGNOSIS"}]
    assert unique_affected_units(cases) == 1
    assert observed_proportion_pct(1, 4) == D("25.0000") and observed_proportion_pct(1, 3) == D("33.3333")
    assert cost_to_allowance_pct(D("180"), D("100")) == D("180.0000") and cost_to_allowance_pct(D("1"), D("0")) is None
    assert threshold_deviation(D("25.5"), D("23.5"), D("24.5")) == D("1.0")
    assert threshold_deviation(D("23"), D("23.5"), D("24.5")) == D("-0.5")
    assert threshold_deviation(D("24"), D("23.5"), D("24.5")) is None
    with pytest.raises(ValueError):
        observed_proportion_pct(0, 0)


# ----------------------------------------------------------------------------------------------
# TELEMETRY_BATCH
# ----------------------------------------------------------------------------------------------
def _obs(i, serial="PSU-0001", value="24.01", unit="V", ts="2027-03-01T10:00:00Z", **over):
    o = {"observation_id": f"OBS-{i}", "serial": serial, "sensor_id": "VOUT", "quantity": "output_voltage_v",
         "value": value, "unit": unit, "timestamp": ts}
    o.update(over)
    return o


def _batch(obs=None, synthetic=True, **over) -> dict:
    p = {"batch_id": "TB-1", "project_id": "PRJ-D", "cohort_ref": "N8C-1", "transport": "FILE_IMPORT",
         "data_origin": "SYNTHETIC" if synthetic else "PRODUCTION",
         "provenance": {"collector_id": "LOGGER-7", "source_file_sha256": SHA},
         "received_at": "2027-03-02T00:00:00Z", "cohort_serials": SERIALS,
         "observations": obs or [_obs(1), _obs(2, ts="2027-03-01T11:00:00Z")],
         "data_label": SYNTHETIC_LIFECYCLE_LABEL if synthetic else None}
    p.update(over)
    return p


def _tart(payload: dict, synthetic: bool = True, **over) -> dict:
    a = {**_art("TB-1", "TELEMETRY_BATCH", payload, "LIFECYCLE"), "source_id": "SRC-LIFE", "synthetic": synthetic,
         "release_stage": "CONCEPT" if synthetic else "PILOT"}
    a.update(over)
    a["source_sha256"] = sha256_hex(canonical_json(a["payload"]))
    return a


@pytest.fixture
def life(src):  # noqa: F811
    src.source("SRC-LIFE", permitted_use=("LIFECYCLE", "CLOSED_LOOP_FEEDBACK"))
    return src


def test_telemetry_batch_passes_and_routes_only_to_n8(life):
    res = life.evaluate(_tart(_batch()), requested_destinations=["N8"])
    assert res["decision"]["decision"] == "PASS", res["decision"]["explanation"]
    assert res["decision"]["allowed_destinations"] == ["N8"]
    prod = life.evaluate(_tart(_batch(synthetic=False), synthetic=False, artifact_id="TB-2"))
    assert prod["decision"]["decision"] == "PASS", prod["decision"]["explanation"]


@pytest.mark.parametrize("payload, code", [
    (_batch(obs=[_obs(1, unit="furlong")]), "TELEMETRY_UNIT_INVALID"),
    (_batch(obs=[_obs(1, unit="A")]), "TELEMETRY_UNIT_INVALID"),                     # current for a voltage
    (_batch(obs=[_obs(1, ts="2027-03-01T10:00:00")]), "TELEMETRY_CLOCK_INVALID"),     # no time zone
    (_batch(obs=[_obs(1, ts="2027-03-05T00:00:00Z")]), "TELEMETRY_CLOCK_INVALID"),    # after receipt
    (_batch(obs=[_obs(1), _obs(1, ts="2027-03-01T12:00:00Z")]), "TELEMETRY_DUPLICATE"),
    (_batch(obs=[_obs(1), _obs(2)]), "TELEMETRY_DUPLICATE"),                          # same serial/sensor/time
])
def test_telemetry_quality_rework(life, payload, code):
    res = life.evaluate(_tart(payload))
    assert code in codes(res) and res["decision"]["decision"] == "REWORK", res["decision"]


@pytest.mark.parametrize("payload, synthetic, code", [
    (_batch(transport="MQTT"), True, "LIVE_INGESTION_PROHIBITED"),
    (_batch(transport="OPC_UA"), True, "LIVE_INGESTION_PROHIBITED"),
    (_batch(provenance={"collector_id": "", "source_file_sha256": SHA}), True, "TELEMETRY_PROVENANCE_MISSING"),
    (_batch(obs=[_obs(1, serial="PSU-9999")]), True, "TELEMETRY_SERIAL_UNPINNED"),
    (_batch(synthetic=True), False, "SYNTHETIC_TELEMETRY_MISLABELLED"),               # synthetic shown as real
    (_batch(synthetic=True, data_label=None), True, "SYNTHETIC_TELEMETRY_MISLABELLED"),
    (_batch(synthetic=False), True, "SYNTHETIC_TELEMETRY_MISLABELLED"),
])
def test_telemetry_hard_blocks(life, payload, synthetic, code):
    res = life.evaluate(_tart(payload, synthetic=synthetic, release_stage="CONCEPT"))
    assert code in codes(res) and res["decision"]["decision"] == "BLOCK", res["decision"]


# ----------------------------------------------------------------------------------------------
# LIFECYCLE_FEEDBACK
# ----------------------------------------------------------------------------------------------
CASES = [{"case_id": "RMA-1", "serial": "PSU-0003", "diagnostic_status": "SIMULATED_CONFIRMED", "service_cost": "120"},
         {"case_id": "RMA-2", "serial": "PSU-0002", "diagnostic_status": "NO_FAULT_FOUND", "service_cost": "40"}]


def _feedback(target="N3", synthetic=True, **over) -> dict:
    p = {"feedback_id": "LCF-1", "target": target, "project_id": "PRJ-D", "cohort_ref": "N8C-1", "bom_ref": "BOM-1@B",
         "assessment_id": "N8A-1", "assessment_sha256": SHA, "review_id": "N8V-1", "approved_by": "lr",
         "prepared_by": ["la"], "state": "READY_FOR_LIFECYCLE_REVIEW",
         "data_origin": "SYNTHETIC" if synthetic else "PRODUCTION",
         "evidence_class": "SYNTHETIC_DEMONSTRATION" if synthetic else "PRODUCTION_EVIDENCE",
         "data_label": SYNTHETIC_LIFECYCLE_LABEL if synthetic else None, "proposal_only": True, "auto_apply": False,
         "engineering_qualification": "NOT_ASSESSED", "proposal_scope": PROPOSAL_ONLY_LABEL, "population": 4,
         "cases": copy.deepcopy(CASES), "affected_units": 1, "observed_proportion_pct": "25.0000",
         "service_cost_total": "160", "currency": "INR", "warranty_allowance": "100", "allowance_ref": "FIN-1@A",
         "cost_to_allowance_pct": "160.0000",
         "proposals": [{"proposal_id": "P-1", "target_node": target, "kind": "ENGINEERING_CHANGE_PROPOSAL",
                        "title": "review output capacitor margin", "rationale": "provisional voltage anomaly",
                        "evidence_refs": ["OBS-9"], "action": "PROPOSE"}]}
    p.update(over)
    return p


def _fart(payload: dict, synthetic: bool = True, **over) -> dict:
    a = {**_art(f"LCF-{payload['target']}", "LIFECYCLE_FEEDBACK", payload, "CLOSED_LOOP_FEEDBACK"),
         "source_id": "SRC-LIFE", "synthetic": synthetic, "release_stage": "CONCEPT" if synthetic else "PILOT",
         "source_artifact_ids": ["BOM-1@B"]}
    a.update(over)
    a["source_sha256"] = sha256_hex(canonical_json(a["payload"]))
    return a


@pytest.mark.parametrize("target", ["N2", "N3", "N4", "N5", "N7"])
def test_feedback_passes_and_routes_only_to_its_target(life, target):
    p = _feedback(target)
    res = life.evaluate(_fart(p), requested_destinations=[target])
    assert res["decision"]["decision"] == "PASS", res["decision"]["explanation"]
    assert res["decision"]["allowed_destinations"] == [target]


def test_feedback_is_never_routed_to_n6_n8_or_by_another_purpose(life):
    res = life.evaluate(_fart(_feedback()))
    assert "N6" not in res["decision"]["allowed_destinations"] and "N8" not in res["decision"]["allowed_destinations"]
    other = life.evaluate(_fart(_feedback(), processing_purpose="LIFECYCLE", artifact_id="LCF-X"))
    assert other["decision"]["allowed_destinations"] == []


@pytest.mark.parametrize("over, code", [
    ({"proposal_scope": "Approved engineering change"}, "PROPOSAL_ONLY_REQUIRED"),
    ({"state": "REWORK"}, "LIFECYCLE_STATE_NOT_READY"),
    ({"approved_by": "la"}, "SEPARATION_OF_DUTIES"),
    ({"affected_units": 2}, "LIFECYCLE_RECOMPUTE_MISMATCH"),
    ({"observed_proportion_pct": "50.0000"}, "LIFECYCLE_RECOMPUTE_MISMATCH"),
    ({"service_cost_total": "120"}, "LIFECYCLE_RECOMPUTE_MISMATCH"),
    ({"cost_to_allowance_pct": "100.0000"}, "LIFECYCLE_RECOMPUTE_MISMATCH"),
    ({"evidence_class": "PRODUCTION_EVIDENCE"}, "SYNTHETIC_EVIDENCE_MISLABELLED"),
    ({"data_label": None}, "SYNTHETIC_EVIDENCE_MISLABELLED"),
    ({"bom_ref": "BOM-404@A"}, "LIFECYCLE_INPUT_UNLOCKED"),
])
def test_feedback_policies_block(life, over, code):
    res = life.evaluate(_fart(_feedback(**over)))
    assert code in codes(res) and res["decision"]["decision"] == "BLOCK", res["decision"]


def test_feedback_structure_and_claim_blocks(life):
    p = _feedback()
    p["proposals"][0]["evidence_refs"] = []
    assert "PROPOSAL_EVIDENCE_MISSING" in codes(life.evaluate(_fart(p)))
    p = _feedback()
    p["proposals"][0]["target_node"] = "N5"
    assert "PROPOSAL_EVIDENCE_MISSING" in codes(life.evaluate(_fart(p, artifact_id="LCF-B")))
    p = _feedback()
    p["cases"][0]["diagnostic_status"] = "CONFIRMED"                     # a real diagnosis in a synthetic batch
    p["cases"][0]["mtbf_hours"] = "50000"
    res = life.evaluate(_fart(p, artifact_id="LCF-C"))
    assert res["decision"]["decision"] == "BLOCK"
    assert {"SYNTHETIC_EVIDENCE_MISLABELLED", "QUALIFICATION_CLAIM_PROHIBITED"} <= codes(res)


def test_feedback_synthetic_shown_as_production_blocks(life):
    res = life.evaluate(_fart(_feedback(synthetic=True), synthetic=False, release_stage="PILOT"))
    assert res["decision"]["decision"] == "BLOCK"
    assert {"SYNTHETIC_EVIDENCE_MISLABELLED"} <= codes(res)
    prod = _feedback(synthetic=False)
    prod["cases"][0]["diagnostic_status"] = "SIMULATED_CONFIRMED"
    res = life.evaluate(_fart(prod, synthetic=False, artifact_id="LCF-P"))
    assert "SYNTHETIC_EVIDENCE_MISLABELLED" in codes(res)


def test_production_feedback_with_real_diagnoses_passes(life):
    p = _feedback(synthetic=False)
    p["cases"][0]["diagnostic_status"] = "CONFIRMED"
    res = life.evaluate(_fart(p, synthetic=False), requested_destinations=["N3"])
    assert res["decision"]["decision"] == "PASS", res["decision"]["explanation"]
