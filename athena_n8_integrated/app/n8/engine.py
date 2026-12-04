"""Deterministic N8 lifecycle engine: pure functions, no I/O, no clock, no model.

    N8.1 genealogy       serial ↔ design revision ↔ N3 BOM line / exact MPN ↔ component lot ↔ N5 supplier;
                         build-record status; N4 test-evidence linkage
    N8.2 telemetry       per-reading checks at import: known serial, unit + dimension, clock (time zone,
                         after receipt, before build), duplicate id / duplicate reading
    N8.3 warranty / RMA  known serial, duplicate case id / duplicate claim, operating hours ≤ hours since
                         build, claim after build, synthetic / production diagnostic labels, currency
    N8.4 anomaly & risk  threshold deviations (provisional), duplicates, cohort grouping by build lot and
                         component lot (count ratios only)
    N8.5 policy          BLOCK > REWORK > READY_FOR_LIFECYCLE_REVIEW; synthetic / production separation
    N8.6 feedback        proposal-only recommendations for N2 / N3 / N4 / N5 / N7, each citing evidence

Unit conversion, affected-unit counting and every ratio come from the shared helpers in ``app.rules``
that N0 also uses to recompute the released feedback. Nothing here estimates a failure rate,
reliability, remaining useful life or engineering qualification.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from ..rules import (AFFECTED_STATUSES, canonical_json, cost_to_allowance_pct, normalize_mpn, observed_proportion_pct,
                     parameter_dimension, sha256_hex, threshold_deviation, to_canonical, unique_affected_units)
from ..units import UnitError
from .models import N8Finding

ENGINE_VERSION = "n8-engine/1.0.0"
CLOCK_SKEW = timedelta(minutes=5)
DUPLICATE_CLAIM_WINDOW_DAYS = 30
ZERO = Decimal(0)

RULES: dict[str, tuple[str, str, str]] = {
    # N8.1 genealogy
    "DESIGN_REVISION_MISMATCH": ("BLOCK", "N8.1", "unit design revision differs from the pinned N3 BOM"),
    "MPN_NOT_IN_BOM": ("BLOCK", "N8.1", "a fitted component's MPN / line is not a populated line of the BOM"),
    "MPN_LINE_MISMATCH": ("BLOCK", "N8.1", "the MPN fitted on a BOM line differs from that line's exact MPN"),
    "BOM_SUPERSEDED": ("BLOCK", "N8.1", "the pinned BOM revision has been superseded by N3"),
    "GENEALOGY_INCOMPLETE": ("REWORK", "N8.1", "a populated BOM line has no component lot recorded for a unit"),
    "SUPPLIER_NOT_SOURCED": ("REWORK", "N8.1", "a component lot's supplier is not the N5-sourced supplier"),
    "TEST_REFERENCE_INVALID": ("REWORK", "N8.1", "an N4 test reference is not a released, current, matching N0 artifact"),
    "TEST_EVIDENCE_UNLINKED": ("REWORK", "N8.1", "a production unit has no valid N4 test-evidence link"),
    "BUILD_RECORD_UNVERIFIED": ("REWORK", "N8.1", "a production build record's EMS supplier is not N5-approved"),
    "BUILD_DATE_IN_FUTURE": ("REWORK", "N8.1", "a build record is dated in the future"),
    "SOURCE_RIGHTS_REVOKED": ("BLOCK", "N8.5", "the cohort's N0 source is no longer APPROVED"),
    # N8.2 / N8.3 data quality
    "TELEMETRY_QUALITY_ISSUES": ("REWORK", "N8.2", "telemetry readings rejected for serial, unit or clock problems"),
    "TELEMETRY_BATCH_REFUSED": ("REWORK", "N8.2", "the N0 telemetry quality gate refused a batch"),
    "NO_ACCEPTED_TELEMETRY": ("REWORK", "N8.2", "no telemetry has passed the N0 gate for this cohort"),
    "WARRANTY_DATA_QUALITY": ("REWORK", "N8.3", "warranty cases rejected for serial, hours, date, label or currency"),
    "CONFIRMED_WITHOUT_EVIDENCE": ("REWORK", "N8.3", "a CONFIRMED diagnosis without diagnostic evidence"),
    # INFO
    "DUPLICATES_EXCLUDED": ("INFO", "N8.4", "duplicate readings / claims were excluded from analysis"),
    "PROVISIONAL_ANOMALY": ("INFO", "N8.4", "readings outside the cohort threshold (provisional, not a diagnosis)"),
    "COHORT_CONCENTRATION": ("INFO", "N8.4", "flagged units concentrate in one build / component lot (count ratio)"),
    "NO_THRESHOLDS": ("INFO", "N8.4", "no telemetry thresholds were defined for the cohort"),
    "WARRANTY_COST_EXCEEDS_ALLOWANCE": ("INFO", "N8.3", "service costs exceed N7's illustrative warranty allowance"),
    "N7_ALLOWANCE_UNREVIEWED": ("INFO", "N8.3", "the N7 warranty allowance is not from a reviewed dossier"),
    "NO_N7_CONTEXT": ("INFO", "N8.3", "no N7 warranty allowance to compare against"),
    "NO_SOURCING_TRACE": ("INFO", "N8.1", "no N5 sourcing handoff was pinned for supplier traceability"),
    "SYNTHETIC_TEST_LINK_ABSENT": ("INFO", "N8.1", "synthetic demonstration units carry no N4 evidence link"),
    "SYNTHETIC_DEMONSTRATION": ("INFO", "N8.5", "fabricated demonstration data: arithmetic only, not evidence"),
    "SIMULATED_DIAGNOSIS": ("INFO", "N8.3", "SIMULATED_CONFIRMED diagnoses are demonstration labels"),
    "NOT_ENGINEERING_QUALIFICATION": ("INFO", "N8.5", "gateway admission is not engineering qualification"),
}
TELEMETRY_QUALITY_CODES = {"UNKNOWN_SERIAL", "UNIT_INVALID", "UNIT_DIMENSION_MISMATCH", "CLOCK_NAIVE", "CLOCK_FUTURE",
                           "CLOCK_BEFORE_BUILD"}
WARRANTY_QUALITY_CODES = {"UNKNOWN_SERIAL", "CLAIM_BEFORE_BUILD", "OPERATING_HOURS_IMPLAUSIBLE",
                          "SYNTHETIC_STATUS_INVALID", "CURRENCY_MISMATCH"}


class Findings:
    def __init__(self) -> None:
        self.items: list[N8Finding] = []

    def add(self, code: str, message: str, refs=()) -> None:
        outcome, stage, _ = RULES[code]
        self.items.append(N8Finding(code=code, outcome=outcome, stage=stage, message=message[:1000],
                                    refs=sorted({str(r) for r in refs})[:50]))


def decide(findings: list[N8Finding]) -> str:
    outcomes = {f.outcome for f in findings}
    return "BLOCK" if "BLOCK" in outcomes else "REWORK" if "REWORK" in outcomes else "READY_FOR_LIFECYCLE_REVIEW"


def _dt(v: Any) -> Optional[datetime]:
    if isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def _utc_key(ts: datetime) -> str:
    return (ts.astimezone(timezone.utc) if ts.tzinfo else ts).isoformat()


def lot_key(c: dict) -> str:
    return f"LOT:{normalize_mpn(c.get('mpn'))}:{c.get('lot_code')}"


# ----------------------------------------------------------------------------------------------
# N8.2 telemetry import checks
# ----------------------------------------------------------------------------------------------
def check_telemetry(observations: list[dict], units: dict[str, dict], received_at: datetime,
                    seen_ids: set[str], seen_keys: set[tuple]) -> list[dict]:
    """Per-reading status. ``seen_ids`` / ``seen_keys`` hold earlier batches' accepted readings."""
    out, ids, keys = [], set(seen_ids), set(seen_keys)
    for o in observations:
        codes: list[str] = []
        rec = {k: (str(o[k]) if k in ("value", "operating_hours") and o.get(k) is not None else o.get(k))
               for k in ("observation_id", "serial", "sensor_id", "quantity", "value", "unit", "operating_hours")}
        ts = _dt(o.get("timestamp"))
        rec["timestamp"] = ts.isoformat() if ts else str(o.get("timestamp"))
        unit = units.get(o.get("serial"))
        if unit is None:
            codes.append("UNKNOWN_SERIAL")
        try:
            cv, cu, dim = to_canonical(Decimal(str(o.get("value"))), str(o.get("unit")))
            rec.update(canonical_value=str(cv), canonical_unit=cu)
            want = parameter_dimension(str(o.get("quantity")))
            if want is not None and want != dim:
                codes.append("UNIT_DIMENSION_MISMATCH")
        except (UnitError, KeyError, ArithmeticError):
            codes.append("UNIT_INVALID")
        if ts is None or ts.tzinfo is None:
            codes.append("CLOCK_NAIVE")
        else:
            if ts - received_at > CLOCK_SKEW:
                codes.append("CLOCK_FUTURE")
            built = _dt((unit or {}).get("manufacturing", {}).get("built_at"))
            if built is not None and built.tzinfo is not None and ts < built:
                codes.append("CLOCK_BEFORE_BUILD")
        key = (o.get("serial"), o.get("sensor_id"), _utc_key(ts) if ts else str(o.get("timestamp")))
        if o.get("observation_id") in ids:
            codes.append("DUPLICATE_OBSERVATION")
        elif key in keys:
            codes.append("DUPLICATE_READING")
        if not codes:
            ids.add(o.get("observation_id"))
            keys.add(key)
        rec.update(status="REJECTED" if codes else "ACCEPTED", codes=codes)
        out.append(rec)
    return out


# ----------------------------------------------------------------------------------------------
# N8.3 warranty import checks
# ----------------------------------------------------------------------------------------------
def check_warranty(cases: list[dict], units: dict[str, dict], data_origin: str, currency: str,
                   earlier: list[dict]) -> list[dict]:
    """Per-case status; ``earlier`` holds previously accepted cases of the cohort."""
    out, accepted = [], list(earlier)
    case_ids = {c["case_id"] for c in earlier}
    for c in cases:
        codes, flags = [], []
        rec = {k: (str(c[k]) if isinstance(c.get(k), (Decimal, int, float)) and k != "diagnostic_evidence" else c.get(k))
               for k in ("case_id", "serial", "failure_label", "symptom", "operating_hours", "diagnostic_status",
                         "diagnostic_evidence", "service_cost", "currency")}
        rec["claim_date"] = str(c.get("claim_date"))
        unit = units.get(c.get("serial"))
        if unit is None:
            codes.append("UNKNOWN_SERIAL")
        if c["case_id"] in case_ids:
            codes.append("DUPLICATE_CASE_ID")
        claim = c["claim_date"] if not isinstance(c["claim_date"], str) else datetime.fromisoformat(c["claim_date"]).date()
        built = _dt((unit or {}).get("manufacturing", {}).get("built_at"))
        if built is not None:
            built_utc = built.astimezone(timezone.utc) if built.tzinfo else built.replace(tzinfo=timezone.utc)
            end = datetime.combine(claim, time(23, 59, 59), tzinfo=timezone.utc)
            if end < built_utc:
                codes.append("CLAIM_BEFORE_BUILD")
            elif Decimal(str(c["operating_hours"])) > Decimal(str((end - built_utc).total_seconds())) / 3600:
                codes.append("OPERATING_HOURS_IMPLAUSIBLE")
        status = c["diagnostic_status"]
        if (data_origin == "SYNTHETIC" and status == "CONFIRMED") or \
                (data_origin == "PRODUCTION" and status == "SIMULATED_CONFIRMED"):
            codes.append("SYNTHETIC_STATUS_INVALID")
        if c["currency"] != currency:
            codes.append("CURRENCY_MISMATCH")
        if not codes:
            for prev in accepted:
                pd = datetime.fromisoformat(str(prev["claim_date"])).date()
                if prev["serial"] == c["serial"] and prev["failure_label"] == c["failure_label"] and \
                        abs((claim - pd).days) <= DUPLICATE_CLAIM_WINDOW_DAYS:
                    codes.append("DUPLICATE_CLAIM")
                    break
        if status == "CONFIRMED" and not c.get("diagnostic_evidence"):
            flags.append("CONFIRMED_WITHOUT_EVIDENCE")
        if status == "SIMULATED_CONFIRMED":
            flags.append("SIMULATED_DIAGNOSIS")
        rec.update(status="REJECTED" if codes else "ACCEPTED", codes=codes, flags=flags)
        if not codes:
            accepted.append(rec)
            case_ids.add(c["case_id"])
        out.append(rec)
    return out


# ----------------------------------------------------------------------------------------------
# N8.1 genealogy
# ----------------------------------------------------------------------------------------------
def genealogy(cohort: dict, bom: dict, sourcing: Optional[dict], test_links: dict[str, dict],
              suppliers: dict[str, str], bom_current: bool, now: datetime, f: Findings) -> dict:
    origin = cohort["data_origin"]
    synthetic = origin == "SYNTHETIC"
    bom_rev = bom.get("design_revision")
    lines = {i.get("line"): i for i in bom.get("items") or [] if isinstance(i, dict) and not i.get("dnp")}
    by_mpn: dict[str, list[int]] = {}
    for ln, item in lines.items():
        by_mpn.setdefault(normalize_mpn(item.get("mpn")), []).append(ln)
    sourced = {x.get("line"): x.get("supplier_id") for x in (sourcing or {}).get("lines") or []}
    if not bom_current:
        f.add("BOM_SUPERSEDED", f"{cohort['bom_ref']} has been superseded by a newer N3 BOM revision",
              [cohort["bom_ref"]])
    if sourcing is None:
        f.add("NO_SOURCING_TRACE", "no N5 sourcing handoff pinned; supplier traceability not checked")
    units_out = []
    for u in cohort["units"]:
        s, codes = u["serial"], []
        if u["design_revision"] != bom_rev:
            codes.append("DESIGN_REVISION_MISMATCH")
            f.add("DESIGN_REVISION_MISMATCH", f"{s}: design revision {u['design_revision']} ≠ BOM {bom_rev}", [s])
        covered, comps = set(), []
        for c in u["components"]:
            line = c.get("line")
            nm = normalize_mpn(c.get("mpn"))
            if line is not None:
                item = lines.get(line)
                if item is None:
                    codes.append("MPN_NOT_IN_BOM")
                    f.add("MPN_NOT_IN_BOM", f"{s}: line {line} is not a populated line of {cohort['bom_ref']}", [s])
                    continue
                if normalize_mpn(item.get("mpn")) != nm:
                    codes.append("MPN_LINE_MISMATCH")
                    f.add("MPN_LINE_MISMATCH", f"{s}: line {line} fitted {c.get('mpn')}, BOM says {item.get('mpn')}",
                          [s, lot_key(c)])
                    continue
                matched = [line]
            else:
                matched = by_mpn.get(nm, [])
                if not matched:
                    codes.append("MPN_NOT_IN_BOM")
                    f.add("MPN_NOT_IN_BOM", f"{s}: {c.get('mpn')} is not on {cohort['bom_ref']}", [s, lot_key(c)])
                    continue
            covered |= set(matched)
            ok_supplier = None
            if sourcing is not None:
                want = {sourced.get(x) for x in matched} - {None}
                ok_supplier = c.get("supplier_id") in want if want else None
                if ok_supplier is False:
                    codes.append("SUPPLIER_NOT_SOURCED")
                    f.add("SUPPLIER_NOT_SOURCED", f"{s}: lot {c.get('lot_code')} of {c.get('mpn')} came from "
                                                  f"{c.get('supplier_id')}, N5 sourced {sorted(want)}", [s, lot_key(c)])
            comps.append({"lines": matched, "mpn": c.get("mpn"), "lot_code": c.get("lot_code"),
                          "supplier_id": c.get("supplier_id"), "lot_key": lot_key(c), "sourced": ok_supplier})
        missing = sorted(set(lines) - covered)
        if missing:
            codes.append("GENEALOGY_INCOMPLETE")
            f.add("GENEALOGY_INCOMPLETE", f"{s}: BOM lines {missing} have no component lot", [s])
        m = u["manufacturing"]
        built = _dt(m.get("built_at"))
        if built is not None and built.tzinfo is not None and built - now > CLOCK_SKEW:
            codes.append("BUILD_DATE_IN_FUTURE")
            f.add("BUILD_DATE_IN_FUTURE", f"{s}: build record dated {built.isoformat()}", [s])
        if synthetic:
            evidence = "SYNTHETIC_DEMONSTRATION"
        elif suppliers.get(m.get("ems_supplier_id")) == "APPROVED":
            evidence = "BUILD_RECORD_VERIFIED"
        else:
            evidence = "BUILD_RECORD_UNVERIFIED"
            codes.append("BUILD_RECORD_UNVERIFIED")
            f.add("BUILD_RECORD_UNVERIFIED", f"{s}: EMS {m.get('ems_supplier_id')} is not an APPROVED N5 supplier",
                  [s, m.get("build_record_id")])
        linkage, refs = "NONE", []
        for t in u.get("test_refs") or []:
            ref = f"{t['artifact_id']}@{t['revision']}"
            link = test_links.get(ref) or {"ok": False, "reason": "not checked"}
            if not link["ok"]:
                codes.append("TEST_REFERENCE_INVALID")
                f.add("TEST_REFERENCE_INVALID", f"{s}: {ref}: {link['reason']}", [s, ref])
                continue
            refs.append(ref)
            level = "UNIT_LEVEL" if s in (link.get("unit_serials") or []) else "DESIGN_LEVEL"
            linkage = "UNIT_LEVEL" if level == "UNIT_LEVEL" or linkage == "UNIT_LEVEL" else "DESIGN_LEVEL"
        if not refs:
            if synthetic:
                f.add("SYNTHETIC_TEST_LINK_ABSENT", f"{s}: synthetic unit, no N4 evidence link", [s])
            else:
                codes.append("TEST_EVIDENCE_UNLINKED")
                f.add("TEST_EVIDENCE_UNLINKED", f"{s}: no valid N4 VERIFICATION_RELEASE link", [s])
        units_out.append({"serial": s, "build_lot": u["build_lot"], "design_revision": u["design_revision"],
                          "built_at": m.get("built_at"), "build_record_id": m.get("build_record_id"),
                          "production_evidence_status": evidence, "test_linkage": linkage, "test_refs": refs,
                          "components": comps, "codes": sorted(set(codes))})
    return {"bom_ref": cohort["bom_ref"], "bom_design_revision": bom_rev, "sourcing_ref": cohort.get("sourcing_ref"),
            "units": units_out, "traceable_units": sum(1 for x in units_out if not x["codes"]),
            "population": len(units_out)}


# ----------------------------------------------------------------------------------------------
# N8.2 / N8.4 telemetry analysis
# ----------------------------------------------------------------------------------------------
def _thresholds(cohort: dict) -> dict[str, dict]:
    out = {}
    for t in cohort.get("thresholds") or []:
        lo = to_canonical(Decimal(str(t["low"])), t["unit"])[0] if t.get("low") is not None else None
        hi = to_canonical(Decimal(str(t["high"])), t["unit"])[0] if t.get("high") is not None else None
        out[t["quantity"]] = {"low": lo, "high": hi, "unit": to_canonical(Decimal(1), t["unit"])[1],
                              "requirement_ref": t.get("requirement_ref")}
    return out


def telemetry(cohort: dict, batches: list[dict], f: Findings) -> dict:
    th = _thresholds(cohort)
    usable = [b for b in batches if b["status"] != "REFUSED"]
    refused = [b for b in batches if b["status"] == "REFUSED"]
    obs = [o for b in usable for o in b["records"] if o["status"] == "ACCEPTED"]
    rejected: dict[str, int] = {}
    for b in batches:
        for o in b["records"]:
            for c in o["codes"]:
                rejected[c] = rejected.get(c, 0) + 1
    if refused:
        f.add("TELEMETRY_BATCH_REFUSED", f"N0 refused {len(refused)} telemetry batch(es): "
                                         + "; ".join(f"{b['batch_ref']} {b['n0']['violated_codes']}" for b in refused),
              [b["batch_id"] for b in refused])
    quality = {c: n for c, n in rejected.items() if c in TELEMETRY_QUALITY_CODES}
    if quality:
        f.add("TELEMETRY_QUALITY_ISSUES", f"rejected readings by reason: {quality}")
    dups = rejected.get("DUPLICATE_OBSERVATION", 0) + rejected.get("DUPLICATE_READING", 0)
    if dups:
        f.add("DUPLICATES_EXCLUDED", f"{dups} duplicate reading(s) excluded")
    if not obs:
        f.add("NO_ACCEPTED_TELEMETRY", "no reading has passed the N8 checks and the N0 gate")
    if not th:
        f.add("NO_THRESHOLDS", "no thresholds defined: anomaly screening skipped")
    anomalies = []
    for o in obs:
        t = th.get(o["quantity"])
        if t is None or o.get("canonical_value") is None:
            continue
        dev = threshold_deviation(Decimal(o["canonical_value"]), t["low"], t["high"])
        if dev is not None:
            anomalies.append({"anomaly_id": f"ANOM-{o['observation_id']}", "observation_id": o["observation_id"],
                              "serial": o["serial"], "quantity": o["quantity"], "timestamp": o["timestamp"],
                              "value": o["canonical_value"], "unit": t["unit"],
                              "low": None if t["low"] is None else str(t["low"]),
                              "high": None if t["high"] is None else str(t["high"]), "deviation": str(dev),
                              "requirement_ref": t["requirement_ref"], "status": "PROVISIONAL"})
    by_q: dict[str, list[dict]] = {}
    for a in anomalies:
        by_q.setdefault(a["quantity"], []).append(a)
    for q, items in sorted(by_q.items()):
        f.add("PROVISIONAL_ANOMALY", f"{len(items)} {q} reading(s) outside [{items[0]['low']}, {items[0]['high']}] "
                                     f"{items[0]['unit']} on {sorted({a['serial'] for a in items})} (provisional)",
              [a["anomaly_id"] for a in items])
    return {"batches": [{"batch_id": b["batch_id"], "batch_ref": b["batch_ref"], "status": b["status"],
                         "accepted": b["accepted"], "rejected": b["rejected"],
                         "n0_decision": (b.get("n0") or {}).get("decision")} for b in batches],
            "accepted_readings": len(obs), "rejected_by_code": rejected,
            "units_with_telemetry": sorted({o["serial"] for o in obs}),
            "thresholds": {q: {"low": None if t["low"] is None else str(t["low"]),
                               "high": None if t["high"] is None else str(t["high"]), "unit": t["unit"],
                               "requirement_ref": t["requirement_ref"]} for q, t in th.items()},
            "anomalies": anomalies, "anomalous_units": sorted({a["serial"] for a in anomalies})}


# ----------------------------------------------------------------------------------------------
# N8.3 warranty analysis
# ----------------------------------------------------------------------------------------------
def warranty(batches: list[dict], population: int, f: Findings) -> dict:
    cases = [c for b in batches for c in b["records"] if c["status"] == "ACCEPTED"]
    rejected: dict[str, int] = {}
    for b in batches:
        for c in b["records"]:
            for code in c["codes"]:
                rejected[code] = rejected.get(code, 0) + 1
    quality = {c: n for c, n in rejected.items() if c in WARRANTY_QUALITY_CODES}
    if quality:
        f.add("WARRANTY_DATA_QUALITY", f"rejected cases by reason: {quality}")
    dups = rejected.get("DUPLICATE_CLAIM", 0) + rejected.get("DUPLICATE_CASE_ID", 0)
    if dups:
        f.add("DUPLICATES_EXCLUDED", f"{dups} duplicate warranty claim(s) excluded")
    unevidenced = [c["case_id"] for c in cases if "CONFIRMED_WITHOUT_EVIDENCE" in c["flags"]]
    if unevidenced:
        f.add("CONFIRMED_WITHOUT_EVIDENCE", f"CONFIRMED without diagnostic evidence: {unevidenced}", unevidenced)
    simulated = [c["case_id"] for c in cases if c["diagnostic_status"] == "SIMULATED_CONFIRMED"]
    if simulated:
        f.add("SIMULATED_DIAGNOSIS", f"{len(simulated)} SIMULATED_CONFIRMED demonstration case(s)", simulated)
    affected = unique_affected_units(cases)
    by_label: dict[str, int] = {}
    for c in cases:
        by_label[c["failure_label"]] = by_label.get(c["failure_label"], 0) + 1
    total = sum((Decimal(c["service_cost"]) for c in cases), ZERO)
    return {"cases_received": sum(len(b["records"]) for b in batches), "cases_accepted": len(cases),
            "rejected_by_code": rejected,
            "affected_units": affected,
            "affected_serials": sorted({c["serial"] for c in cases if c["diagnostic_status"] in AFFECTED_STATUSES}),
            "observed_proportion_pct": str(observed_proportion_pct(affected, population)),
            "no_fault_found": sum(1 for c in cases if c["diagnostic_status"] == "NO_FAULT_FOUND"),
            "open_cases": sum(1 for c in cases if c["diagnostic_status"] in ("REPORTED", "UNDER_DIAGNOSIS")),
            "by_failure_label": by_label, "service_cost_total": str(total),
            "cases": [{"case_id": c["case_id"], "serial": c["serial"], "diagnostic_status": c["diagnostic_status"],
                       "service_cost": c["service_cost"], "failure_label": c["failure_label"]} for c in cases],
            "arithmetic_note": "affected / population is a count ratio on the records supplied, not a failure rate"}


# ----------------------------------------------------------------------------------------------
# N8.4 cohort analysis
# ----------------------------------------------------------------------------------------------
def cohort_analysis(gen: dict, flagged: set[str], f: Findings) -> dict:
    population = gen["population"]
    groups: dict[str, set[str]] = {}
    meta: dict[str, dict] = {}
    for u in gen["units"]:
        groups.setdefault(f"BUILD_LOT:{u['build_lot']}", set()).add(u["serial"])
        meta.setdefault(f"BUILD_LOT:{u['build_lot']}", {"kind": "BUILD_LOT", "build_lot": u["build_lot"]})
        for c in u["components"]:
            groups.setdefault(c["lot_key"], set()).add(u["serial"])
            meta.setdefault(c["lot_key"], {"kind": "COMPONENT_LOT", "mpn": c["mpn"], "lot_code": c["lot_code"],
                                           "supplier_id": c["supplier_id"], "lines": c["lines"]})
    out, concentrations = [], []
    for key in sorted(groups):
        members = groups[key]
        hit = members & flagged
        row = {"group": key, **meta[key], "units": len(members), "flagged_units": len(hit),
               "flagged_serials": sorted(hit),
               "flagged_share_pct": str(observed_proportion_pct(len(hit), len(members)))}
        out.append(row)
        if flagged and hit == flagged and len(members) < population:
            concentrations.append(row)
            f.add("COHORT_CONCENTRATION", f"all {len(flagged)} flagged unit(s) are in {key} ({len(members)} of "
                                          f"{population} units); count ratio, not a failure rate", [key, *hit])
    return {"population": population, "flagged_units": sorted(flagged), "groups": out,
            "concentrations": concentrations,
            "arithmetic_note": "shares are counts within the supplied cohort; no statistical significance is claimed"}


# ----------------------------------------------------------------------------------------------
# N8.6 proposals
# ----------------------------------------------------------------------------------------------
def _proposal(target: str, kind: str, key: str, title: str, rationale: str, evidence: list[str]) -> dict:
    pid = "P-" + sha256_hex(canonical_json({"t": target, "k": kind, "key": key}))[:16]
    return {"proposal_id": pid, "target_node": target, "kind": kind, "title": title[:300], "rationale": rationale[:1500],
            "evidence_refs": sorted(set(evidence))[:50], "action": "PROPOSE", "origin": "N8_RULES"}


def proposals(tel: dict, war: dict, ca: dict, n7: dict) -> list[dict]:
    out: list[dict] = []
    by_q: dict[str, list[dict]] = {}
    for a in tel["anomalies"]:
        by_q.setdefault(a["quantity"], []).append(a)
    for q, items in sorted(by_q.items()):
        ids = [a["anomaly_id"] for a in items] + [a["observation_id"] for a in items]
        serials = sorted({a["serial"] for a in items})
        out.append(_proposal("N4", "TEST_IMPROVEMENT", q, f"Review N4 test coverage and limits for {q}",
                             f"{len(items)} provisional {q} reading(s) outside [{items[0]['low']}, {items[0]['high']}] "
                             f"{items[0]['unit']} on {serials}. Proposal: confirm the verification limits, guard band "
                             f"and screening cover this field condition.", ids + serials))
        reqs = sorted({a["requirement_ref"] for a in items if a.get("requirement_ref")})
        if reqs:
            out.append(_proposal("N2", "REQUIREMENT_REVIEW", q, f"Confirm requirement {', '.join(reqs)} against field "
                                                               f"{q} readings",
                                 f"Readings on {serials} fell outside the limit derived from {reqs}. Proposal: review "
                                 "whether the requirement and its operating envelope reflect field use.", ids + reqs))
    flagged = set(ca["flagged_units"])
    lots = [c for c in ca["concentrations"] if c["kind"] == "COMPONENT_LOT"]
    for c in lots:
        ev = [c["group"], *c["flagged_serials"]]
        out.append(_proposal("N5", "SUPPLIER_INVESTIGATION", c["group"],
                             f"Investigate lot {c['lot_code']} of {c['mpn']} from {c['supplier_id']}",
                             f"All flagged units ({c['flagged_serials']}) carry this lot ({c['units']} of "
                             f"{ca['population']} units). Proposal: request lot traceability and incoming-inspection "
                             "records; no supplier status change is made.", ev))
        out.append(_proposal("N3", "ENGINEERING_CHANGE_PROPOSAL", c["group"],
                             f"Assess design margin for BOM line(s) {c['lines']} ({c['mpn']})",
                             f"Flagged units concentrate in lot {c['lot_code']}. Proposal: review derating / tolerance "
                             "stack-up for this position; any change goes through N3 engineering change control.", ev))
    if flagged and not lots:
        ev = sorted(flagged) + [a["anomaly_id"] for a in tel["anomalies"]]
        out.append(_proposal("N3", "ENGINEERING_CHANGE_PROPOSAL", "cohort", "Design-level review of flagged units",
                             f"Flagged units {sorted(flagged)} share no discriminating lot. Proposal: review the design "
                             "margin for the flagged quantity / failure label under N3 change control.", ev))
    if war["affected_units"] and not by_q:
        labels = sorted({c["failure_label"] for c in war["cases"] if c["diagnostic_status"] in AFFECTED_STATUSES})
        out.append(_proposal("N4", "TEST_IMPROVEMENT", "warranty:" + ",".join(labels),
                             f"Add screening for {', '.join(labels)}",
                             f"{war['affected_units']} affected unit(s) with no telemetry anomaly. Proposal: review "
                             "whether N4 tests would detect these failure labels.",
                             war["affected_serials"] + [c["case_id"] for c in war["cases"]]))
    total = Decimal(war["service_cost_total"])
    if total > 0 and n7.get("warranty_allowance") is not None:
        ratio = n7.get("cost_to_allowance_pct")
        over = ratio is not None and Decimal(ratio) > 100
        out.append(_proposal("N7", "WARRANTY_COST_REVIEW", "warranty-cost",
                             "Review the warranty allowance" + (" (service costs exceed it)" if over else ""),
                             f"Service costs {total} {n7.get('currency')} vs illustrative allowance "
                             f"{n7['warranty_allowance']} ({ratio} %). Proposal: review the allowance assumption; "
                             "N8 changes no budget.",
                             [c["case_id"] for c in war["cases"]] + ([n7["allowance_ref"]] if n7.get("allowance_ref")
                                                                     else [])))
    return out


# ----------------------------------------------------------------------------------------------
# N8.5 analyze
# ----------------------------------------------------------------------------------------------
def analyze(cohort: dict, bom: dict, sourcing: Optional[dict], test_links: dict[str, dict], suppliers: dict[str, str],
            bom_current: bool, source_ok: bool, telemetry_batches: list[dict], warranty_batches: list[dict],
            n7: dict, now: datetime) -> dict:
    f = Findings()
    if not source_ok:
        f.add("SOURCE_RIGHTS_REVOKED", f"N0 source {cohort['source_id']} is no longer APPROVED", [cohort["source_id"]])
    gen = genealogy(cohort, bom, sourcing, test_links, suppliers, bom_current, now, f)
    tel = telemetry(cohort, telemetry_batches, f)
    war = warranty(warranty_batches, gen["population"], f)
    flagged = set(tel["anomalous_units"]) | set(war["affected_serials"])
    ca = cohort_analysis(gen, flagged, f)
    n7c = dict(n7)
    if n7.get("status") == "NONE":
        f.add("NO_N7_CONTEXT", "no N7 finance assessment for this project")
        n7c["cost_to_allowance_pct"] = None
    elif n7.get("currency") != cohort["currency"]:
        f.add("NO_N7_CONTEXT", f"N7 currency {n7.get('currency')} ≠ cohort currency {cohort['currency']}")
        n7c["cost_to_allowance_pct"] = None
    else:
        allowance = Decimal(str(n7["warranty_allowance"])) if n7.get("warranty_allowance") is not None else None
        ratio = cost_to_allowance_pct(Decimal(war["service_cost_total"]), allowance) if allowance else None
        n7c["cost_to_allowance_pct"] = None if ratio is None else str(ratio)
        if n7.get("status") != "N7_REVIEWED":
            f.add("N7_ALLOWANCE_UNREVIEWED", "the warranty allowance comes from an unreviewed N7 assessment")
        if ratio is not None and ratio > 100:
            f.add("WARRANTY_COST_EXCEEDS_ALLOWANCE", f"service costs {war['service_cost_total']} are {ratio} % of the "
                                                     f"illustrative allowance {allowance}")
    if cohort["data_origin"] == "SYNTHETIC":
        f.add("SYNTHETIC_DEMONSTRATION", "every figure is fabricated demonstration arithmetic")
    f.add("NOT_ENGINEERING_QUALIFICATION", "N8 and N0 decisions are data-quality / policy decisions only")
    props = proposals(tel, war, ca, n7c)
    return {"genealogy": gen, "telemetry": tel, "warranty": war, "cohort_analysis": ca, "n7_context": n7c,
            "findings": f.items, "proposals": props, "state": decide(f.items)}


def evidence_index(cohort: dict, telemetry_batches: list[dict], warranty_batches: list[dict],
                   assessment: Optional[dict]) -> set[str]:
    """Every identifier a human or AI proposal may cite for this project."""
    ids = {cohort["bom_ref"]} | ({cohort["sourcing_ref"]} if cohort.get("sourcing_ref") else set())
    for u in cohort["units"]:
        ids |= {u["serial"], f"BUILD_LOT:{u['build_lot']}", u["manufacturing"]["build_record_id"]}
        ids |= {lot_key(c) for c in u["components"]}
        ids |= {f"{t['artifact_id']}@{t['revision']}" for t in u.get("test_refs") or []}
    for b in telemetry_batches + warranty_batches:
        ids.add(b["batch_id"])
        for r in b["records"]:
            ids.add(r.get("observation_id") or r.get("case_id"))
    if assessment:
        ids |= {a["anomaly_id"] for a in assessment["telemetry"]["anomalies"]}
        ids |= {p["proposal_id"] for p in assessment["proposals"]}
        ids |= {x["code"] for x in assessment["findings"]}
    return {i for i in ids if i}
