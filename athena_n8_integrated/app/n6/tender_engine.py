"""Deterministic N6 v2 tender engine: pure functions, no I/O, no clock, no model.

    N6.1 amendments      numbered, gap-free corrigenda against the exact current revision hash; changes must be
                         internally consistent (no duplicate / missing clauses, deadlines only extend, every
                         document / clause cross-reference resolves)
    N6.2 compliance      clause-by-clause matrix: latest claim per clause (STALE when an amendment changed the
                         clause after the claim), owner verification, linked documents, outstanding issues
    N6.3 completeness    required documents prepared (with a file hash), evidence references resolve, bid
                         and internal preparation deadlines
    N6.4 commercial risk margin vs N7 policy on the N7 adjusted project cost, price floor, performance security
                         + EMD exposure vs simulated N7 cash headroom
    N6.5 bid / no-bid    NO_BID > REWORK > BID_CANDIDATE_FOR_INTERNAL_REVIEW; pricing sensitivity scenarios that
                         never touch the base quotation

Every amount comes from the shared Decimal helpers in ``app.rules`` that N0 uses to recompute the package.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from ..rules import (canonical_json, contribution_margin_pct, minimum_selling_price, scale_pct, security_exposure,
                     sha256_hex)

ENGINE_VERSION = "n6-tender-engine/2.0.0"

RULES: dict[str, tuple[str, str, str]] = {
    "TENDER_SOURCE_REVOKED": ("BLOCK", "N6.1", "the tender's N0 source is no longer APPROVED"),
    "MANDATORY_CLAUSE_NOT_MET": ("BLOCK", "N6.2", "a mandatory clause is claimed DOES_NOT_COMPLY"),
    "MANDATORY_CLAUSE_PARTIAL": ("REWORK", "N6.2", "a mandatory clause is only partially met"),
    "MANDATORY_CLAUSE_UNCLAIMED": ("REWORK", "N6.2", "a mandatory clause has no current claim"),
    "MANDATORY_CLAUSE_UNVERIFIED": ("REWORK", "N6.2", "a mandatory claim is not verified by its reviewer owner"),
    "CLAIM_STALE_AFTER_AMENDMENT": ("REWORK", "N6.2", "an amendment changed the clause after it was claimed"),
    "ELIGIBILITY_DECLARATION_MISSING": ("REWORK", "N6.2", "an eligibility claim has no synthetic declaration"),
    "PREFERRED_CLAUSE_GAP": ("INFO", "N6.2", "a preferred clause is not (fully) met"),
    "CLAUSE_EVIDENCE_UNRESOLVED": ("REWORK", "N6.3", "claimed evidence does not resolve"),
    "REQUIRED_DOCUMENT_MISSING": ("REWORK", "N6.3", "a mandatory document is not prepared"),
    "BID_DEADLINE_PASSED": ("BLOCK", "N6.3", "the bid due date has passed"),
    "PREPARATION_DEADLINE_AT_RISK": ("REWORK", "N6.3", "inside the internal preparation buffer before the due date"),
    "N7_COST_BASIS_REQUIRED": ("REWORK", "N6.4", "no LIVE reviewed N7 dossier to screen the margin against"),
    "TERMS_QUANTITY_MISMATCH": ("REWORK", "N6.4", "the N6 terms quantity differs from the tender quantity"),
    "MARGIN_BELOW_POLICY": ("BLOCK", "N6.4", "contribution margin below N7's policy minimum"),
    "PRICE_BELOW_FLOOR": ("REWORK", "N6.4", "unit price below the N7 price floor at the target margin"),
    "CASH_EXPOSURE_EXCEEDS_HEADROOM": ("BLOCK", "N6.4", "performance security + EMD exceed simulated cash headroom"),
    "SYNTHETIC_TENDER": ("INFO", "N6.5", "synthetic tender: declarations, evidence and approvals are fabricated"),
    "NO_EXTERNAL_SUBMISSION": ("INFO", "N6.6", "internal draft only; nothing is submitted to any portal"),
}


class AmendmentError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def finding(code: str, message: str, refs=()) -> dict:
    outcome, stage, _ = RULES[code]
    return {"code": code, "outcome": outcome, "stage": stage, "message": message[:1000],
            "refs": sorted({str(r) for r in refs})[:50]}


def decide(findings: list[dict]) -> str:
    outcomes = {f["outcome"] for f in findings}
    return "NO_BID" if "BLOCK" in outcomes else "REWORK" if "REWORK" in outcomes else "BID_CANDIDATE_FOR_INTERNAL_REVIEW"


def as_datetime(v: Any) -> datetime:
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def revision_sha(tender_id: str, revision: int, intake: dict, changed: dict, amendments: list[dict]) -> str:
    return sha256_hex(canonical_json({"tender_id": tender_id, "revision": revision, "intake": intake,
                                      "clause_changed_in": changed, "amendments": amendments}))


def cross_check(intake: dict) -> None:
    clauses = {c["clause_id"] for c in intake["clauses"]}
    docs = {d["doc_id"] for d in intake["required_documents"]}
    for c in intake["clauses"]:
        missing = sorted(set(c.get("evidence_required") or []) - docs)
        if missing:
            raise AmendmentError("TENDER_INCONSISTENT", f"clause {c['clause_id']} requires undeclared documents {missing}")
    for d in intake["required_documents"]:
        missing = sorted(set(d.get("linked_clauses") or []) - clauses)
        if missing:
            raise AmendmentError("TENDER_INCONSISTENT", f"document {d['doc_id']} links unknown clauses {missing}")


def apply_amendment(intake: dict, changed: dict, amendments: list[dict], revision: int, current_sha: str,
                    am: dict) -> tuple[dict, dict]:
    """Returns (new intake, new clause_changed_in) or raises ``AmendmentError``."""
    if am["amendment_no"] != revision + 1:
        raise AmendmentError("AMENDMENT_SEQUENCE", f"expected amendment {revision + 1}, got {am['amendment_no']}")
    if am["base_revision_sha256"] != current_sha:
        raise AmendmentError("AMENDMENT_BASE_MISMATCH", "the amendment was issued against a different tender revision")
    issued, due = as_datetime(am["issued_at"]), as_datetime(intake["bid_due_at"])
    if amendments and issued < as_datetime(amendments[-1]["issued_at"]):
        raise AmendmentError("AMENDMENT_INCONSISTENT", "issued before the previous amendment")
    if issued >= due:
        raise AmendmentError("AMENDMENT_INCONSISTENT", "issued at or after the bid due date")
    new, chg = copy.deepcopy(intake), dict(changed)
    clauses = {c["clause_id"]: c for c in new["clauses"]}
    docs = {d["doc_id"]: d for d in new["required_documents"]}
    nxt = revision + 1
    for ch in am["changes"]:
        op = ch["op"]
        if op in ("ADD_CLAUSE", "MODIFY_CLAUSE"):
            c = ch.get("clause")
            if not c:
                raise AmendmentError("AMENDMENT_INCONSISTENT", f"{op} needs a clause")
            exists = c["clause_id"] in clauses
            if (op == "ADD_CLAUSE") == exists:
                raise AmendmentError("AMENDMENT_INCONSISTENT", f"{op}: clause {c['clause_id']} "
                                                               f"{'already exists' if exists else 'does not exist'}")
            clauses[c["clause_id"]] = c
            chg[c["clause_id"]] = nxt
        elif op == "REMOVE_CLAUSE":
            if ch.get("clause_id") not in clauses:
                raise AmendmentError("AMENDMENT_INCONSISTENT", f"REMOVE_CLAUSE: {ch.get('clause_id')} does not exist")
            clauses.pop(ch["clause_id"])
            chg[ch["clause_id"]] = nxt
        elif op == "ADD_DOCUMENT":
            d = ch.get("document")
            if not d or d["doc_id"] in docs:
                raise AmendmentError("AMENDMENT_INCONSISTENT", "ADD_DOCUMENT needs a new document")
            docs[d["doc_id"]] = d
        elif op == "REMOVE_DOCUMENT":
            if ch.get("doc_id") not in docs:
                raise AmendmentError("AMENDMENT_INCONSISTENT", f"REMOVE_DOCUMENT: {ch.get('doc_id')} does not exist")
            docs.pop(ch["doc_id"])
        elif op == "EXTEND_DEADLINE":
            if ch.get("bid_due_at") is None or as_datetime(ch["bid_due_at"]) <= as_datetime(new["bid_due_at"]):
                raise AmendmentError("AMENDMENT_INCONSISTENT", "a deadline amendment may only extend the due date")
            new["bid_due_at"] = ch["bid_due_at"]
        elif op == "CHANGE_SECURITY":
            if ch.get("performance_security_pct") is None and ch.get("emd_amount") is None:
                raise AmendmentError("AMENDMENT_INCONSISTENT", "CHANGE_SECURITY needs a percentage or an EMD amount")
            for k in ("performance_security_pct", "emd_amount"):
                if ch.get(k) is not None:
                    new[k] = ch[k]
    new["clauses"] = sorted(clauses.values(), key=lambda c: c["clause_id"])
    new["required_documents"] = sorted(docs.values(), key=lambda d: d["doc_id"])
    cross_check(new)
    return new, chg


# ----------------------------------------------------------------------------------------------
# N6.2 / N6.3 compliance matrix
# ----------------------------------------------------------------------------------------------
def matrix(intake: dict, changed: dict, submissions: list[dict], resolve: Callable[[str], tuple[bool, str]]) -> dict:
    """Clause-by-clause view from the ordered evidence submissions (claims, owner checks, documents)."""
    claims: dict[str, dict] = {}
    checks: dict[str, dict] = {}
    docs: dict[str, dict] = {}
    for sub in submissions:
        for c in sub["claims"]:
            claims[c["clause_id"]] = {**c, "claimed_by": sub["submitted_by"], "claimed_at": sub["submitted_at"],
                                      "revision": sub["tender_revision"], "evidence_id": sub["evidence_id"]}
            checks.pop(c["clause_id"], None)                     # a new claim needs a new check
        for k in sub["checks"]:
            checks[k["clause_id"]] = {**k, "checked_by": sub["submitted_by"], "checked_at": sub["submitted_at"],
                                      "evidence_id": sub["evidence_id"]}
        for d in sub["documents"]:
            docs[d["doc_id"]] = {**d, "updated_by": sub["submitted_by"], "updated_at": sub["submitted_at"]}
    doc_rows = []
    for d in intake["required_documents"]:
        st = docs.get(d["doc_id"])
        status = st["status"] if st else "PENDING"
        doc_rows.append({"doc_id": d["doc_id"], "title": d["title"], "kind": d["kind"], "mandatory": d["mandatory"],
                         "status": status, "file_sha256": (st or {}).get("file_sha256"),
                         "updated_by": (st or {}).get("updated_by"), "synthetic": True})
    doc_status = {d["doc_id"]: d for d in doc_rows}
    rows = []
    for c in intake["clauses"]:
        cid, claim, check = c["clause_id"], claims.get(c["clause_id"]), checks.get(c["clause_id"])
        issues: list[str] = []
        if claim is not None and claim["revision"] < changed.get(cid, 0):
            status = "STALE"
            issues.append(f"amendment {changed[cid]} changed this clause after the claim (revision {claim['revision']})")
        elif claim is None:
            status = "MISSING"
            issues.append("no claim")
        elif claim["position"] == "DOES_NOT_COMPLY":
            status = "NON_COMPLIANT"
            issues.append("claimed DOES_NOT_COMPLY")
        elif check is not None and check["verified"] and claim["position"] == "COMPLIES":
            status = "VERIFIED"
        elif claim["position"] == "PARTIAL":
            status = "PARTIAL"
            issues.append("partial compliance needs a deviation decision")
        else:
            status = "CLAIMED"
            issues.append(f"awaiting verification by {c['reviewer_owner']}" if check is None
                          else f"{c['reviewer_owner']} did not verify: {check['note']}")
        unresolved = []
        for ref in (claim or {}).get("evidence_refs") or []:
            ok, why = resolve(ref)
            if not ok:
                unresolved.append(f"{ref}: {why}")
        if unresolved:
            issues += [f"evidence unresolved — {u}" for u in unresolved]
        if claim and c["category"] == "ELIGIBILITY" and not (claim.get("declaration") or "").strip():
            issues.append("eligibility claim without a synthetic declaration")
        linked = [doc_status[x] for x in c.get("evidence_required") or [] if x in doc_status]
        for d in linked:
            if d["status"] != "PREPARED" and d["mandatory"]:
                issues.append(f"document {d['doc_id']} is {d['status']}")
        rows.append({"clause_id": cid, "category": c["category"], "requirement": c["requirement"], "text": c["text"],
                     "upstream_ref": c.get("upstream_ref"), "reviewer_owner": c["reviewer_owner"],
                     "claim": None if claim is None else {k: claim.get(k) for k in (
                         "position", "evidence_refs", "declaration", "claimed_by", "claimed_at", "revision")},
                     "evidence_status": status, "verified_by": check["checked_by"] if status == "VERIFIED" else None,
                     "unresolved_evidence": unresolved,
                     "documents": [{"doc_id": d["doc_id"], "status": d["status"]} for d in linked],
                     "changed_in_revision": changed.get(cid, 0), "outstanding_issues": issues, "synthetic": True})
    mand = [r for r in rows if r["requirement"] == "MANDATORY"]
    pref = [r for r in rows if r["requirement"] == "PREFERRED"]
    req_docs = [d for d in doc_rows if d["mandatory"]]
    return {"clauses": rows, "documents": doc_rows,
            "summary": {"mandatory": len(mand), "mandatory_verified": sum(r["evidence_status"] == "VERIFIED" for r in mand),
                        "preferred": len(pref), "preferred_met": sum(r["evidence_status"] in ("VERIFIED", "CLAIMED")
                                                                     and r["claim"]["position"] == "COMPLIES"
                                                                     for r in pref if r["claim"]),
                        "required_documents": len(req_docs),
                        "documents_prepared": sum(d["status"] == "PREPARED" for d in req_docs),
                        "outstanding_issues": sum(len(r["outstanding_issues"]) for r in rows)
                        + sum(1 for d in req_docs if d["status"] != "PREPARED")}}


def compliance_findings(intake: dict, m: dict, now: datetime) -> list[dict]:
    out = []
    for r in m["clauses"]:
        cid = [r["clause_id"]]
        if r["unresolved_evidence"]:
            out.append(finding("CLAUSE_EVIDENCE_UNRESOLVED", f"{r['clause_id']}: {r['unresolved_evidence']}", cid))
        if r["claim"] and r["category"] == "ELIGIBILITY" and not (r["claim"].get("declaration") or "").strip():
            out.append(finding("ELIGIBILITY_DECLARATION_MISSING", f"{r['clause_id']} has no synthetic declaration", cid))
        if r["requirement"] == "PREFERRED":
            if r["evidence_status"] not in ("VERIFIED", "CLAIMED") or (r["claim"] or {}).get("position") != "COMPLIES":
                out.append(finding("PREFERRED_CLAUSE_GAP", f"{r['clause_id']} is {r['evidence_status']}", cid))
            continue
        code = {"NON_COMPLIANT": "MANDATORY_CLAUSE_NOT_MET", "PARTIAL": "MANDATORY_CLAUSE_PARTIAL",
                "MISSING": "MANDATORY_CLAUSE_UNCLAIMED", "CLAIMED": "MANDATORY_CLAUSE_UNVERIFIED",
                "STALE": "CLAIM_STALE_AFTER_AMENDMENT"}.get(r["evidence_status"])
        if code:
            out.append(finding(code, f"{r['clause_id']}: {'; '.join(r['outstanding_issues'])}", cid))
    for d in m["documents"]:
        if d["mandatory"] and d["status"] != "PREPARED":
            out.append(finding("REQUIRED_DOCUMENT_MISSING", f"{d['doc_id']} ({d['kind']}) is {d['status']}", [d["doc_id"]]))
    due = as_datetime(intake["bid_due_at"])
    if now >= due:
        out.append(finding("BID_DEADLINE_PASSED", f"bid due {due.isoformat()} has passed"))
    elif now >= due - timedelta(days=intake["prep_buffer_days"]):
        out.append(finding("PREPARATION_DEADLINE_AT_RISK", f"inside the {intake['prep_buffer_days']}-day preparation "
                                                           f"buffer before {due.isoformat()}"))
    return out


# ----------------------------------------------------------------------------------------------
# N6.4 commercial & risk, N6.5 bid / no-bid and sensitivity
# ----------------------------------------------------------------------------------------------
def commercial_risk(intake: dict, c: dict) -> tuple[dict, list[dict]]:
    """``c``: cost_basis, project_cost, unit_price, quantity (terms), min_margin_policy_pct, target_margin,
    cash_min_balance, cash_buffer (from the LIVE N7 dossier)."""
    out: list[dict] = []
    revenue = Decimal(str(c["unit_price"])) * int(c["quantity"])
    pct, emd = Decimal(str(intake["performance_security_pct"])), Decimal(str(intake["emd_amount"]))
    exposure = security_exposure(revenue, pct, emd)
    risk = {"revenue": str(revenue), "unit_price": str(c["unit_price"]), "quantity": int(c["quantity"]),
            "performance_security_pct": str(pct), "emd_amount": str(emd), "security_exposure": str(exposure),
            "cost_basis": c["cost_basis"], "project_cost": None, "contribution_margin_pct": None,
            "min_margin_policy_pct": None, "p_min_unit": None, "cash_min_balance": None, "cash_buffer": None,
            "cash_headroom": None, "exposure_within_headroom": None}
    if int(c["quantity"]) != int(intake["quantity"]):
        out.append(finding("TERMS_QUANTITY_MISMATCH", f"terms quantity {c['quantity']} ≠ tender {intake['quantity']}"))
    if c["cost_basis"] != "N7_REVIEWED_DOSSIER":
        out.append(finding("N7_COST_BASIS_REQUIRED", f"cost basis is {c['cost_basis']}"))
        return risk, out
    cost = Decimal(str(c["project_cost"]))
    margin = contribution_margin_pct(revenue, cost)
    policy = Decimal(str(c["min_margin_policy_pct"]))
    p_min_unit = minimum_selling_price(cost, Decimal(str(c["target_margin"])), int(c["quantity"]))
    low, buffer = Decimal(str(c["cash_min_balance"])), Decimal(str(c["cash_buffer"]))
    headroom = low - buffer
    risk.update(project_cost=str(cost), contribution_margin_pct=str(margin), min_margin_policy_pct=str(policy),
                p_min_unit=str(p_min_unit), target_margin=str(c["target_margin"]), cash_min_balance=str(low),
                cash_buffer=str(buffer), cash_headroom=str(headroom), exposure_within_headroom=exposure <= headroom,
                headroom_after_security=str(headroom - exposure))
    if margin < policy:
        out.append(finding("MARGIN_BELOW_POLICY", f"margin {margin} % < N7 policy {policy} %"))
    if Decimal(str(c["unit_price"])) < p_min_unit:
        out.append(finding("PRICE_BELOW_FLOOR", f"unit price {c['unit_price']} < floor {p_min_unit}"))
    if exposure > headroom:
        out.append(finding("CASH_EXPOSURE_EXCEEDS_HEADROOM", f"security + EMD {exposure} > simulated headroom {headroom}"))
    return risk, out


def sensitivity(risk: dict, scenarios: list[dict]) -> list[dict]:
    """Each scenario is computed from the locked base; the base quotation is never modified."""
    revenue, cost = Decimal(risk["revenue"]), Decimal(risk["project_cost"])
    policy, headroom = Decimal(risk["min_margin_policy_pct"]), Decimal(risk["cash_headroom"])
    base_margin, qty = Decimal(risk["contribution_margin_pct"]), int(risk["quantity"])
    out = []
    for s in scenarios:
        d, ci, extra = (Decimal(str(s.get(k) or 0)) for k in ("price_discount_pct", "cost_increase_pct",
                                                               "additional_security_pct"))
        rev = scale_pct(revenue, -d)
        cst = scale_pct(cost, ci)
        margin = contribution_margin_pct(rev, cst)
        pct = Decimal(risk["performance_security_pct"]) + extra
        exposure = security_exposure(rev, pct, Decimal(risk["emd_amount"]))
        floor = minimum_selling_price(cst, Decimal(risk["target_margin"]), qty)
        unit = (rev / qty).quantize(Decimal("0.01"))
        breaches = [x for x, bad in (("MARGIN_BELOW_POLICY", margin < policy), ("PRICE_BELOW_FLOOR", unit < floor),
                                     ("CASH_EXPOSURE_EXCEEDS_HEADROOM", exposure > headroom)) if bad]
        out.append({"scenario_id": s["scenario_id"], "label": s["label"], "price_discount_pct": str(d),
                    "cost_increase_pct": str(ci), "additional_security_pct": str(extra), "revenue": str(rev),
                    "unit_price": str(unit), "project_cost": str(cst), "contribution_margin_pct": str(margin),
                    "margin_delta_pct": str(margin - base_margin), "price_floor_unit": str(floor),
                    "performance_security_pct": str(pct), "security_exposure": str(exposure),
                    "cash_headroom": str(headroom), "headroom_after_security": str(headroom - exposure),
                    "breaches": breaches, "screen": "BREACHES_POLICY" if breaches else "WITHIN_POLICY"})
    return out


__all__ = ["ENGINE_VERSION", "RULES", "AmendmentError", "apply_amendment", "as_datetime", "commercial_risk",
           "compliance_findings", "cross_check", "decide", "finding", "matrix", "revision_sha", "sensitivity"]
