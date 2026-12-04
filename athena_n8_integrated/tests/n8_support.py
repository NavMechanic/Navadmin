"""Helpers for the N8 tests: the N5-sourced two-line 24 V PSU BOM, a reviewed N7 dossier (warranty
allowance ₹100) and a 4-unit cohort with telemetry and warranty / RMA files.

All data is fictional. The SYNTHETIC cohort is fabricated demonstration arithmetic:

    units PSU-SYN-0001 … 0004, design revision B, build lots BL-1 (0001, 0002) / BL-2 (0003, 0004)
    capacitor lot LOT-C-A on 0001, 0002, 0004; LOT-C-B on 0003 only (the lot that concentrates the anomaly)
    threshold output_voltage_v 23.5 … 24.5 V (PRD requirement R-002)
    telemetry: 24.0x V readings, one 25.20 V reading on 0003 (provisional anomaly), one reading in mV
    warranty: RMA-1 on 0003 OUTPUT_VOLTAGE_OUT_OF_SPEC SIMULATED_CONFIRMED ₹180; RMA-2 on 0002 NO_FAULT_FOUND ₹40
    → 1 affected unit of 4 (25.0000 % count ratio), service cost ₹220 = 220.0000 % of the ₹100 allowance
"""
from __future__ import annotations

import copy
from typing import Any, Optional

from n5_support import BOURNS, MURATA, NOW, days, iso
from n7_support import PID, PRD, N7Flow

SHA_A, SHA_B, SHA_C, SHA_D = "a" * 64, "b" * 64, "c" * 64, "d" * 64
SERIALS = ["PSU-SYN-0001", "PSU-SYN-0002", "PSU-SYN-0003", "PSU-SYN-0004"]


class N8Flow(N7Flow):
    # ------------------------------------------------------------------ upstream N0 → N7
    def lifecycle_ready(self, n7: bool = True) -> None:
        self.finance_ready()
        if n7:
            self.approved()                                        # reviewed N7 dossier with WARRANTY ₹100
        for sid, origin in (("SRC-LIFE-SYN", "SYNTHETIC"), ("SRC-LIFE", "REAL")):
            self.c.source(sid, permitted_use=("LIFECYCLE", "CLOSED_LOOP_FEEDBACK"), data_origin=origin,
                          publisher="field telemetry / service partner files")
        payload = self.sourcing_payload()
        self.bom_ref = payload["bom_ref"]
        self.supplier = {ln["line"]: ln["supplier_id"] for ln in payload["lines"]}

    def bom_items(self) -> list[dict]:
        aid = self.bom_ref.split("@")[0]
        return self.c.get(f"/v1/artifacts/{aid}", "aud").json()["canonical_artifact"]["payload"]["items"]

    # ------------------------------------------------------------------ N8.1 cohort
    def unit(self, serial: str, lot_c: str = "LOT-C-A", build_lot: str = "BL-1", rev: str = "B",
             test_refs: Optional[list[dict]] = None, ems: str = "SUP-EMS-1", built: float = -120, **over: Any) -> dict:
        comps = []
        for item in self.bom_items():
            if item.get("dnp"):
                continue
            lot = lot_c if item["mpn"] == MURATA else "LOT-L-A"
            comps.append({"line": item["line"], "mpn": item["mpn"], "lot_code": lot,
                          "supplier_id": self.supplier.get(item["line"], "SUP-DIST-A"),
                          "quantity": int(item.get("quantity") or item.get("qty_per_unit") or 1)})
        u = {"serial": serial, "build_lot": build_lot, "design_revision": rev,
             "manufacturing": {"build_record_id": f"BR-{serial}", "ems_supplier_id": ems,
                               "build_record_sha256": SHA_A, "station": "LINE-1", "built_at": iso(days(built))},
             "components": comps, "test_refs": test_refs or []}
        u.update(over)
        return u

    def cohort_body(self, origin: str = "SYNTHETIC", ref: str = "COH-1", units=None, **over: Any) -> dict:
        src = "SRC-LIFE-SYN" if origin == "SYNTHETIC" else "SRC-LIFE"
        aid, rev = self.bom_ref.split("@")
        n7 = next((x for x in getattr(self, "handoff", {}).get("packages", []) if x["target"] == "N7"), None)
        body = {"cohort_ref": ref, "prd_id": PRD, "bom": {"artifact_id": aid, "revision": rev},
                "sourcing": {"artifact_id": n7["artifact_id"], "revision": n7["revision"]} if n7 else None,
                "data_origin": origin, "source_id": src, "feedback_source_id": src, "currency": "INR",
                "units": units if units is not None else [
                    self.unit(SERIALS[0]), self.unit(SERIALS[1]), self.unit(SERIALS[2], lot_c="LOT-C-B", build_lot="BL-2"),
                    self.unit(SERIALS[3], build_lot="BL-2")],
                "thresholds": [{"quantity": "output_voltage_v", "unit": "V", "low": "23.5", "high": "24.5",
                                "requirement_ref": "R-002"}]}
        body.update(over)
        return copy.deepcopy(body)

    def cohort(self, body: Optional[dict] = None, who: str = "la", expect: int = 201, pid: str = PID) -> dict:
        r = self.c.post(f"/v1/n8/projects/{pid}/cohorts", who, json=body if body is not None else self.cohort_body())
        assert r.status_code == expect, r.text
        self.last_cohort = r.json() if expect == 201 else getattr(self, "last_cohort", None)
        return r.json()

    # ------------------------------------------------------------------ N8.2 / N8.3 imports
    @staticmethod
    def obs(i: int, serial: str, value: str = "24.02", unit: str = "V", at: float = -30, **over: Any) -> dict:
        o = {"observation_id": f"OBS-{i:04d}", "serial": serial, "sensor_id": "VOUT", "quantity": "output_voltage_v",
             "value": value, "unit": unit, "timestamp": iso(days(at) + __import__("datetime").timedelta(hours=i)),
             "operating_hours": str(100 + i)}
        o.update(over)
        return o

    def telemetry_body(self, cohort_id: str, obs: Optional[list[dict]] = None, origin: str = "SYNTHETIC",
                       sha: str = SHA_B, **over: Any) -> dict:
        body = {"batch_ref": "TB-1", "cohort_id": cohort_id, "data_origin": origin, "transport": "FILE_IMPORT",
                "provenance": {"collector_id": "LOGGER-7", "gateway_id": "GW-1", "firmware": "1.4.2",
                               "source_file_sha256": sha},
                "received_at": iso(days(-1)),
                "observations": obs if obs is not None else [
                    self.obs(1, SERIALS[0], "24.01"), self.obs(2, SERIALS[1], "23.98"),
                    self.obs(3, SERIALS[2], "25.20"), self.obs(4, SERIALS[3], "24010", unit="mV"),
                    self.obs(5, SERIALS[0], "24.03")]}
        body.update(over)
        return body

    def import_telemetry(self, body: dict, who: str = "la", expect: int = 201, pid: str = PID) -> dict:
        r = self.c.post(f"/v1/n8/projects/{pid}/telemetry/import", who, json=body)
        assert r.status_code == expect, r.text
        return r.json()

    @staticmethod
    def rma(case_id: str, serial: str, status: str = "SIMULATED_CONFIRMED", label: str = "OUTPUT_VOLTAGE_OUT_OF_SPEC",
             cost: str = "180", hours: str = "500", claim: float = -10, **over: Any) -> dict:
        c = {"case_id": case_id, "serial": serial, "claim_date": days(claim).date().isoformat(), "failure_label": label,
             "symptom": "output drifts high under load", "operating_hours": hours, "diagnostic_status": status,
             "diagnostic_evidence": ["SVC-REPORT-1"] if status == "CONFIRMED" else [], "service_cost": cost,
             "currency": "INR"}
        c.update(over)
        return c

    def warranty_body(self, cohort_id: str, cases: Optional[list[dict]] = None, origin: str = "SYNTHETIC",
                      sha: str = SHA_C, **over: Any) -> dict:
        body = {"batch_ref": "WB-1", "cohort_id": cohort_id, "data_origin": origin,
                "source": {"service_partner_id": "SVC-PARTNER-1", "source_file_sha256": sha},
                "received_at": iso(days(-1)),
                "cases": cases if cases is not None else [
                    self.rma("RMA-1", SERIALS[2]),
                    self.rma("RMA-2", SERIALS[1], status="NO_FAULT_FOUND", label="INTERMITTENT_SHUTDOWN", cost="40")]}
        body.update(over)
        return body

    def import_warranty(self, body: dict, who: str = "la", expect: int = 201, pid: str = PID) -> dict:
        r = self.c.post(f"/v1/n8/projects/{pid}/warranty/import", who, json=body)
        assert r.status_code == expect, r.text
        return r.json()

    # ------------------------------------------------------------------ N8.4 – N8.6
    def life_analyze(self, cohort_id: str, who: str = "la", expect: int = 201, pid: str = PID) -> dict:
        r = self.c.post(f"/v1/n8/projects/{pid}/analyze", who, json={"cohort_id": cohort_id})
        assert r.status_code == expect, r.text
        return r.json()

    def life_review(self, sha: str, who: str = "lr", decision: str = "APPROVED", pid: str = PID):
        return self.c.post(f"/v1/n8/projects/{pid}/review", who,
                           json={"assessment_sha256": sha, "decision": decision,
                                 "reason": "genealogy, imports and arithmetic checked"})

    def synthetic_cohort_analyzed(self) -> tuple[dict, dict]:
        """lifecycle_ready → cohort → telemetry → warranty → analyze (READY)."""
        self.lifecycle_ready()
        c = self.cohort()
        self.import_telemetry(self.telemetry_body(c["cohort_id"]))
        self.import_warranty(self.warranty_body(c["cohort_id"]))
        a = self.life_analyze(c["cohort_id"])
        return c, a


def blocking(a: dict) -> list[tuple[str, str]]:
    return [(f["code"], f["message"]) for f in a["findings"] if f["outcome"] != "INFO"]


def codes(a: dict, outcome: Optional[str] = None) -> set[str]:
    return {f["code"] for f in a["findings"] if outcome is None or f["outcome"] == outcome}


__all__ = ["N8Flow", "SERIALS", "BOURNS", "MURATA", "NOW", "days", "iso", "PID", "blocking", "codes"]
