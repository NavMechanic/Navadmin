"""N7 finance service: analyze → assessment → independent review → N0-checked FINANCE_DOSSIER → N6.

    analyze    N7.1–N7.5 on a pinned input set: the N5 SOURCING_HANDOFF released to N7 (hash-verified,
               live), its BOM, the current N6 customer terms, and separately evidenced development,
               manufacturing, allowance and added costs plus the supplier / project payment schedule.
               The Decimal engine (``engine.py``) is the only authority for figures and the state.
    review     a finance_approver who prepared nothing quotes the exact assessment SHA-256. An approval of
               an INTERNAL_FINANCE_DRAFT_READY assessment submits FIN-{project}-N6 to the N0 pipeline,
               which recomputes every figure, and releases it to N6 only (nonbinding, simulated funding).
    stale      a newer assessment, an N5 handoff that is BLOCKED or superseded (BOM / PRD / rights) or a
               newer N6 terms version makes the assessment and its dossier STALE. Reviews of a stale
               assessment are rejected; N6 must reassess against the new dossier.

There is no bank, ERP, tax, GST or lender integration and nothing here is a binding commitment.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from sqlalchemy import select

from ..errors import N0Error
from ..governance import record_approval, release_handoff
from ..models import (NONBINDING_FINANCE_LABEL, SIMULATED_FUNDING_LABEL, ApprovalRequest, Artifact, EvaluateRequest,
                      HandoffReleaseRequest)
from ..n5.downstream import verify_released_handoff
from ..n5.service import _next_revision
from ..repository import Repository, dump, new_id
from ..rules import canonical_json, normalize_revision, sha256_hex
from ..security import Principal
from . import N7_FINANCE_VERSION, engine
from .config import N7Settings
from .db import N7AssessmentRow, N7CaseRow, N7DossierRow, N7FeedbackRow, N7FinanceEventRow, N7ReviewRow
from .models import (ADDITIONAL_CATEGORIES, ALLOWANCE_CATEGORIES, DEVELOPMENT_CATEGORIES, FeedbackRequest,
                     FinanceCaseRequest, FinanceReviewRequest, N7Assessment, N7Dossier, N7FeedbackRecord, N7Review)

APPROVER_ROLE = "finance_approver"


def _hash(model, field: str) -> str:
    return sha256_hex(canonical_json({k: v for k, v in dump(model).items() if k != field}))


def _split(ref: str) -> tuple[str, str]:
    aid, _, rev = ref.partition("@")
    return aid, normalize_revision(rev) or rev


class FinanceService:
    def __init__(self, state, settings: N7Settings) -> None:
        self.state, self.db, self.store, self.clock = state, state.db, state.store, state.clock
        self.pipeline, self.settings = state.pipeline, settings
        # (tenant, project_id, event, detail) — N6 commercial subscribes to require reassessment
        self.dossier_listeners: list[Callable[[str, str, str, dict], None]] = []
        state.n5.handoff_listeners.append(self.on_handoff_status)

    # ==========================================================================================
    # helpers
    # ==========================================================================================
    @staticmethod
    def _svc(p: Principal) -> Principal:
        return Principal(principal_id=f"svc-n7@{p.tenant_id}", tenant_id=p.tenant_id, roles=["node_service"],
                         assigned_roles=["service"], nodes=["N7"], clearance=p.clearance, auth_method="internal")

    @staticmethod
    def _audit(s, p: Principal, event_type: str, subject: str, details: dict) -> None:
        Repository(s).append_audit(tenant_id=p.tenant_id, event_type=event_type, actor_id=p.principal_id,
                                   actor_roles=p.roles, subject=subject, details=details)

    def _event(self, s, tenant: str, project_id: str, subject: str, status: str, actor: str, **details: Any) -> None:
        s.add(N7FinanceEventRow(event_id=new_id("N7FE"), tenant_id=tenant, project_id=project_id, subject=subject,
                                status=status, record={"subject": subject, "status": status, "actor": actor,
                                                       "at": self.clock().isoformat(), **details}))
        s.flush()

    def _notify(self, tenant: str, project_id: str, event: str, detail: dict) -> None:
        for listener in self.dossier_listeners:
            listener(tenant, project_id, event, detail)

    def _assessments(self, tenant: str, project_id: str) -> list[N7Assessment]:
        with self.db.session() as s:
            rows = s.scalars(select(N7AssessmentRow).where(N7AssessmentRow.tenant_id == tenant,
                                                           N7AssessmentRow.project_id == project_id)
                             .order_by(N7AssessmentRow.created_at, N7AssessmentRow.assessment_id))
            return [N7Assessment.model_validate(r.record) for r in rows]

    def _latest(self, tenant: str, project_id: str) -> N7Assessment:
        rows = self._assessments(tenant, project_id)
        if not rows:
            raise N0Error(404, "NO_ASSESSMENT", f"project {project_id} has no N7 finance assessment")
        return rows[-1]

    def _case(self, tenant: str, case_id: str) -> FinanceCaseRequest:
        with self.db.session() as s:
            row = s.get(N7CaseRow, case_id)
            if row is None or row.tenant_id != tenant:
                raise N0Error(404, "CASE_NOT_FOUND", f"{case_id} not found")
            return FinanceCaseRequest.model_validate(row.record["case"])

    def _reviews(self, tenant: str, assessment_id: str) -> list[N7Review]:
        with self.db.session() as s:
            rows = s.scalars(select(N7ReviewRow).where(N7ReviewRow.tenant_id == tenant,
                                                       N7ReviewRow.assessment_id == assessment_id)
                             .order_by(N7ReviewRow.created_at))
            return [N7Review.model_validate(r.record) for r in rows]

    def _dossiers(self, tenant: str, project_id: str) -> list[N7Dossier]:
        with self.db.session() as s:
            rows = s.scalars(select(N7DossierRow).where(N7DossierRow.tenant_id == tenant,
                                                        N7DossierRow.project_id == project_id)
                             .order_by(N7DossierRow.created_at))
            return [N7Dossier.model_validate(r.record) for r in rows]

    def _events(self, tenant: str, project_id: str) -> list[dict]:
        with self.db.session() as s:
            rows = s.scalars(select(N7FinanceEventRow).where(N7FinanceEventRow.tenant_id == tenant,
                                                             N7FinanceEventRow.project_id == project_id)
                             .order_by(N7FinanceEventRow.created_at, N7FinanceEventRow.event_id))
            return [r.record for r in rows]

    # ==========================================================================================
    # N7.1 – N7.5 analyze
    # ==========================================================================================
    def _validate_case(self, req: FinanceCaseRequest, currency: str) -> None:
        f = req.funding
        if f.basis != "SIMULATED" or f.bank_verified:
            raise N0Error(422, "BANK_VERIFICATION_CLAIMED", "N7 has no bank integration: funding must be SIMULATED "
                                                            "with bank_verified false (opening cash and buffer are "
                                                            "planning assumptions)")
        groups = ((req.development_costs, DEVELOPMENT_CATEGORIES, "development_costs"),
                  (req.allowances, ALLOWANCE_CATEGORIES, "allowances"),
                  (req.additional_costs, ADDITIONAL_CATEGORIES, "additional_costs"))
        for items, allowed, name in groups:
            bad = [c.cost_id for c in items if c.category not in allowed]
            if bad:
                raise N0Error(422, "CATEGORY_MISMATCH", f"{name} {bad} must use categories {list(allowed)}")
        ids = [c.cost_id for c in req.development_costs + req.allowances + req.additional_costs] + \
              [m.cost_id for m in req.manufacturing_costs] + [a.cost_id for a in req.stress.added_costs]
        dup = sorted({i for i in ids if ids.count(i) > 1} | ({"MATERIAL"} & set(ids)))
        if dup:
            raise N0Error(422, "DUPLICATE_COST_ID", f"cost ids must be unique and not MATERIAL: {dup}")
        # payments may only settle MATERIAL or a planned cost (stress added costs are hypothetical)
        known = {"MATERIAL"} | (set(ids) - {a.cost_id for a in req.stress.added_costs})
        for m in req.supplier_payments:
            if m.direction != "OUT":
                raise N0Error(422, "PAYMENT_DIRECTION", f"{m.movement_id}: supplier / project payments are OUT; "
                                                        "customer receipts come from the N6 terms")
            if m.cost_ref not in known:
                raise N0Error(422, "UNKNOWN_COST_REF", f"{m.movement_id} pays {m.cost_ref!r}, not MATERIAL or a cost id")
        mids = [m.movement_id for m in req.supplier_payments]
        if len(set(mids)) != len(mids):
            raise N0Error(422, "DUPLICATE_MOVEMENT_ID", "payment movement ids must be unique")
        ccys = {c.currency for c in req.development_costs + req.allowances + req.additional_costs} | \
            {m.currency for m in req.manufacturing_costs} | {m.currency for m in req.supplier_payments} | {f.currency}
        if ccys != {currency}:
            raise N0Error(422, "CURRENCY_MISMATCH", f"every figure must be in the N5 base currency {currency} (N7 "
                                                    f"does no FX conversion); got {sorted(ccys)}")

    def _resolve_evidence(self, repo: Repository, tenant: str, req: FinanceCaseRequest) -> dict[str, str]:
        out: dict[str, str] = {}
        for c in [*req.development_costs, *req.allowances, *req.additional_costs, *req.manufacturing_costs]:
            for e in c.evidence:
                if e.kind != "N0_ARTIFACT":
                    continue
                if "@" not in e.ref:
                    out[c.cost_id] = f"{e.ref} is not ARTIFACT_ID@REVISION"
                    continue
                aid, rev = _split(e.ref)
                row = repo.get_artifact(tenant, aid, rev)
                d = repo.latest_decision(tenant, aid, rev) if row else None
                if row is None or d is None or d.decision != "PASS":
                    out[c.cost_id] = f"{e.ref} does not resolve to an N0 PASS artifact"
                elif e.sha256 and e.sha256 != row.payload_sha256:
                    out[c.cost_id] = f"{e.ref} payload hash differs from the cited sha256"
        return out

    def analyze(self, p: Principal, project_id: str, req: FinanceCaseRequest) -> N7Assessment:
        t = p.tenant_id
        if req.funding.basis != "SIMULATED" or req.funding.bank_verified:      # checked first: never stored
            self._validate_case(req, req.funding.currency)
        terms = self.state.n6c.terms(t, req.n6_terms.terms_id, req.n6_terms.version)
        latest_terms = self.state.n6c.terms(t, req.n6_terms.terms_id)
        if latest_terms["version"] != terms["version"]:
            raise N0Error(409, "TERMS_SUPERSEDED", f"N6 terms {terms['terms_id']} v{terms['version']} are superseded "
                                                   f"by v{latest_terms['version']}")
        if terms["project_id"] != project_id:
            raise N0Error(409, "PROJECT_MISMATCH", f"N6 terms belong to project {terms['project_id']}")
        sh = req.sourcing_handoff
        sourcing, h = verify_released_handoff(self.state, p, sh.artifact_id, sh.revision, "N7")
        with self.db.session() as s:
            repo = Repository(s)
            art = repo.get_artifact(t, sh.artifact_id, normalize_revision(sh.revision) or sh.revision)
            if art.project_id != project_id:
                raise N0Error(409, "PROJECT_MISMATCH", f"{sh.artifact_id} belongs to project {art.project_id}")
            sourcing_ref = f"{art.artifact_id}@{art.revision}"
            bom_aid, bom_rev = _split(sourcing["bom_ref"])
            bom = repo.get_artifact(t, bom_aid, bom_rev)
            bom_items = ((bom.canonical or {}).get("payload") or {}).get("items") or [] if bom else []
            unresolved = self._resolve_evidence(repo, t, req)
        if _split(sourcing["prd_ref"])[0] != f"PRD-{req.prd_id}":
            raise N0Error(409, "PRD_MISMATCH", f"the N5 handoff was costed for {sourcing['prd_ref']}, not {req.prd_id}")
        if terms["currency"] != sourcing["base_currency"]:
            raise N0Error(422, "CURRENCY_MISMATCH", f"N6 terms are in {terms['currency']}, N5 costing in "
                                                    f"{sourcing['base_currency']}")
        self._validate_case(req, sourcing["base_currency"])
        case_body = req.model_dump(mode="json")
        case_sha = sha256_hex(canonical_json(case_body))
        with self.db.session() as s:
            prior = list(s.scalars(select(N7CaseRow).where(N7CaseRow.tenant_id == t,
                                                           N7CaseRow.project_id == project_id)))
        if any(c.case_ref == req.case_ref for c in prior):
            raise N0Error(409, "DUPLICATE_CASE", f"case {req.case_ref} was already analyzed for {project_id}")
        if any(c.case_sha256 == case_sha for c in prior):
            raise N0Error(409, "DUPLICATE_CASE", "an identical case was already analyzed for this project")
        result = engine.analyze(req, sourcing, bom_items, terms, unresolved, self.settings.min_contribution_margin_pct,
                                self.settings.default_target_margin)
        case_id = new_id("N7C")
        a = N7Assessment(
            assessment_id=new_id("N7A"), tenant_id=t, project_id=project_id, case_id=case_id, case_ref=req.case_ref,
            case_sha256=case_sha,
            pinned={"sourcing_ref": sourcing_ref, "handoff_id": h.handoff_id, "bom_ref": sourcing["bom_ref"],
                    "prd_ref": sourcing["prd_ref"], "design_revision": sourcing.get("design_revision"),
                    "n5_report_sha256": sourcing.get("report_sha256"), "sourcing_payload_sha256": art.payload_sha256,
                    "n6_terms_ref": f"{terms['terms_id']}@{terms['version']}", "n6_terms_sha256": terms["terms_sha256"],
                    "release_source_id": req.release_source_id, "terms_recorded_by": terms["recorded_by"]},
            state=result["state"], cost=result["cost"], cash=result["cash"], stress=result["stress"],
            findings=result["findings"], synthetic_draft=bool(req.synthetic or sourcing.get("_synthetic")),
            engine_version=engine.ENGINE_VERSION, created_by=p.principal_id, created_at=self.clock())
        a = a.model_copy(update={"assessment_sha256": _hash(a, "assessment_sha256")})
        superseded = self._assessments(t, project_id)
        with self.db.session() as s:
            s.add(N7CaseRow(case_id=case_id, tenant_id=t, project_id=project_id, case_ref=req.case_ref,
                            case_sha256=case_sha, record={"case": case_body, "submitted_by": p.principal_id,
                                                          "submitted_at": self.clock().isoformat()}))
            s.add(N7AssessmentRow(assessment_id=a.assessment_id, tenant_id=t, project_id=project_id, case_id=case_id,
                                  assessment_sha256=a.assessment_sha256, state=a.state, record=dump(a)))
            repo = Repository(s)
            repo.add_edge(t, f"artifact:{sourcing_ref}", f"n7_assessment:{a.assessment_id}", "COSTED_IN", node="N7")
            repo.add_edge(t, f"n6_terms:{terms['terms_id']}@{terms['version']}", f"n7_assessment:{a.assessment_id}",
                          "PRICED_IN", node="N7")
            self._event(s, t, project_id, f"assessment:{a.assessment_id}", a.state, p.principal_id,
                        assessment_sha256=a.assessment_sha256)
            for old in superseded:
                self._event(s, t, project_id, f"assessment:{old.assessment_id}", "SUPERSEDED", p.principal_id,
                            reason=f"superseded by assessment {a.assessment_id}")
            self._audit(s, p, "N7_FINANCE_ANALYZED", f"n7_assessment:{a.assessment_id}",
                        {"project_id": project_id, "state": a.state, "assessment_sha256": a.assessment_sha256,
                         "codes": sorted({x.code for x in a.findings if x.outcome != "INFO"})})
        if superseded:
            self._notify(t, project_id, "N7_COSTS_CHANGED", {"assessment_id": a.assessment_id,
                                                            "assessment_sha256": a.assessment_sha256})
        return a

    # ==========================================================================================
    # live status
    # ==========================================================================================
    def stale_reasons(self, tenant: str, a: N7Assessment, latest_id: Optional[str] = None) -> list[str]:
        reasons = []
        latest_id = latest_id or self._latest(tenant, a.project_id).assessment_id
        if latest_id != a.assessment_id:
            reasons.append(f"superseded by assessment {latest_id}")
        live = self.state.n5.handoff_status(tenant, a.pinned["handoff_id"])
        if live["status"] == "BLOCKED":
            reasons += [f"N5 handoff BLOCKED: {r}" for r in live["reasons"]]
        aid, rev = _split(a.pinned["sourcing_ref"])
        with self.db.session() as s:
            top = Repository(s).latest_revision(tenant, aid)
        if top is not None and top.revision != rev:
            reasons.append(f"N5 costing revised: {aid} is now @{top.revision} (BOM / costing revision change)")
        terms_id, version = a.pinned["n6_terms_ref"].rsplit("@", 1)
        latest = self.state.n6c.terms(tenant, terms_id)
        if str(latest["version"]) != version:
            reasons.append(f"N6 terms {terms_id} revised to v{latest['version']}")
        return reasons

    def _verify(self, a: N7Assessment) -> None:
        if _hash(a.model_copy(update={"assessment_sha256": None}), "assessment_sha256") != a.assessment_sha256:
            raise N0Error(409, "ASSESSMENT_TAMPERED", f"stored assessment {a.assessment_id} does not match its hash")

    def assessment(self, tenant: str, project_id: str) -> dict:
        a = self._latest(tenant, project_id)
        reasons = self.stale_reasons(tenant, a, a.assessment_id)
        reviews = self._reviews(tenant, a.assessment_id)
        return {"assessment": dump(a), "live_status": "STALE" if reasons else "CURRENT", "stale_reasons": reasons,
                "review": dump(reviews[-1]) if reviews else None}

    # ==========================================================================================
    # dossier payload / preview
    # ==========================================================================================
    def _preparers(self, tenant: str, a: N7Assessment) -> list[str]:
        with self.db.session() as s:
            row = s.get(N7CaseRow, a.case_id)
            submitter = row.record.get("submitted_by") if row else None
        return sorted({x for x in (a.created_by, submitter, a.pinned.get("terms_recorded_by")) if x})

    def _payload(self, tenant: str, a: N7Assessment, review_id: str, approver: Optional[str]) -> dict:
        c, cash, st = a.cost, a.cash, a.stress
        m = st["assumptions"]
        case = self._case(tenant, a.case_id)
        added = [{"movement_id": x.cost_id, "direction": "OUT", "date": x.date.isoformat(), "amount": str(x.amount),
                  "cost_ref": x.cost_id, "cost_class": "NON_MATERIAL", "label": x.description}
                 for x in case.stress.added_costs]
        keys = ("movement_id", "direction", "date", "amount", "cost_ref", "cost_class", "label")
        return {
            "dossier_id": "N7D-" + sha256_hex(canonical_json({"a": a.assessment_id, "r": review_id}))[:24],
            "target": "N6", "project_id": a.project_id, "prd_ref": a.pinned["prd_ref"],
            "sourcing_ref": a.pinned["sourcing_ref"], "bom_ref": a.pinned["bom_ref"],
            "n6_terms_ref": a.pinned["n6_terms_ref"], "case_id": a.case_id, "assessment_id": a.assessment_id,
            "assessment_sha256": a.assessment_sha256, "review_id": review_id, "approved_by": approver,
            "prepared_by": self._preparers(tenant, a), "state": a.state, "currency": c["currency"],
            "quantity": c["quantity"], "unit_price": c["unit_price"], "material_baseline": c["material_baseline"],
            "development_total": c["development_total"], "manufacturing_total": c["manufacturing_total"],
            "baseline_cost": c["baseline_cost"], "additional_costs": c["additional_costs"],
            "contingency_rate": c["contingency_rate"], "contingency": c["contingency"],
            "revised_cost": c["revised_cost"], "revenue": c["revenue"],
            "contribution_margin_pct": c["contribution_margin_pct"], "target_margin": c["target_margin"],
            "min_margin_policy_pct": c["min_margin_policy_pct"], "p_min_project": c["p_min_project"],
            "p_min_unit": c["p_min_unit"],
            "cash": {"opening_cash": cash["opening_cash"], "minimum_cash_buffer": cash["minimum_cash_buffer"],
                     "as_of": cash["as_of"], "funding_basis": "SIMULATED", "bank_verified": False,
                     "funding_label": SIMULATED_FUNDING_LABEL, "min_balance": cash["min_balance"],
                     "min_balance_date": cash["min_balance_date"],
                     "movements": [{k: mv.get(k) for k in keys} for mv in cash["movements"]]},
            "stress": {"assumptions": {"material_escalation_pct": m["material_escalation_pct"],
                                       "non_material_escalation_pct": m["non_material_escalation_pct"],
                                       "customer_delay_days": m["customer_delay_days"], "added_costs": added},
                       "min_balance": st["min_balance"], "min_balance_date": st["min_balance_date"],
                       "revised_cost": st["revised_cost"], "contribution_margin_pct": st["contribution_margin_pct"],
                       "illustrative": True},
            "binding": False, "nonbinding_scope": NONBINDING_FINANCE_LABEL, "synthetic_draft": a.synthetic_draft}

    def preview(self, tenant: str, project_id: str) -> dict:
        a = self._latest(tenant, project_id)
        reasons = self.stale_reasons(tenant, a, a.assessment_id)
        blockers = list(reasons)
        if a.state != "INTERNAL_FINANCE_DRAFT_READY":
            blockers.append(f"state is {a.state}: " + "; ".join(f"{x.code}" for x in a.findings
                                                              if x.outcome in ("BLOCK", "REWORK")))
        if self._reviews(tenant, a.assessment_id):
            blockers.append("this assessment has already been reviewed")
        return {"preview": True, "released": False, "artifact_id": f"FIN-{project_id}-N6",
                "payload": self._payload(tenant, a, "PENDING_REVIEW", None), "reviewable": not blockers,
                "blockers": blockers, "requires": {"role": APPROVER_ROLE, "assessment_sha256": a.assessment_sha256,
                                                   "not_one_of": self._preparers(tenant, a)}}

    # ==========================================================================================
    # N7.6 independent review → controlled release to N6
    # ==========================================================================================
    def review(self, p: Principal, project_id: str, req: FinanceReviewRequest) -> N7Review:
        t = p.tenant_id
        rows = self._assessments(t, project_id)
        if not rows:
            raise N0Error(404, "NO_ASSESSMENT", f"project {project_id} has no N7 finance assessment")
        a = rows[-1]
        if req.assessment_sha256 != a.assessment_sha256:
            if any(x.assessment_sha256 == req.assessment_sha256 for x in rows[:-1]):
                raise N0Error(409, "STALE_REVIEW", f"that assessment is superseded by {a.assessment_id} (costing or "
                                                   "input revision change); review the current assessment hash")
            raise N0Error(409, "ASSESSMENT_HASH_MISMATCH", "the review must quote the current assessment's SHA-256")
        self._verify(a)
        if self._reviews(t, a.assessment_id):
            raise N0Error(409, "DUPLICATE_REVIEW", f"assessment {a.assessment_id} has already been reviewed")
        reasons = self.stale_reasons(t, a, a.assessment_id)
        if reasons:
            raise N0Error(409, "STALE_REVIEW", "; ".join(reasons))
        if p.principal_id in self._preparers(t, a):
            raise N0Error(403, "SEPARATION_OF_DUTIES", "the finance approver cannot be the analyst, case submitter or "
                                                       "the N6 terms author")
        if req.decision == "APPROVED":
            if a.state == "BLOCK":
                raise N0Error(409, "BLOCK_NOT_APPROVABLE", "a BLOCK finance assessment can never be approved")
            if a.state == "REWORK":
                raise N0Error(409, "REWORK_OPEN", "resolve the REWORK findings and re-analyze first")
        review_id = new_id("N7V")
        with self.db.session() as s:
            ev = Repository(s).append_approval(
                tenant_id=t, artifact_id=f"n7-assessment:{a.assessment_id}", exact_revision=a.assessment_sha256[:32],
                approver_id=p.principal_id, approver_role=APPROVER_ROLE, decision=req.decision,
                scope="EVIDENCE_ATTESTATION", reason=f"{req.reason[:400]} | assessment {a.assessment_sha256[:16]}")
        dossier = self._release(p, a, review_id) if req.decision == "APPROVED" else None
        rv = N7Review(review_id=review_id, tenant_id=t, project_id=project_id, assessment_id=a.assessment_id,
                      assessment_sha256=a.assessment_sha256, reviewer=p.principal_id, decision=req.decision,
                      reason=req.reason, approval_event_id=ev.approval_id, reviewed_at=self.clock(),
                      dossier=dump(dossier) if dossier else None)
        with self.db.session() as s:
            s.add(N7ReviewRow(review_id=review_id, tenant_id=t, project_id=project_id, assessment_id=a.assessment_id,
                              record=dump(rv)))
            repo = Repository(s)
            repo.add_edge(t, f"approval:{ev.approval_id}", f"n7_assessment:{a.assessment_id}",
                          "APPROVES" if req.decision == "APPROVED" else "REJECTS", scope="N7_FINANCE_REVIEW")
            status = f"REVIEW_{req.decision}" + (f"_{dossier.status}" if dossier else "")
            self._event(s, t, project_id, f"assessment:{a.assessment_id}", status, p.principal_id, review_id=review_id,
                        dossier_id=dossier.dossier_id if dossier else None)
            self._audit(s, p, f"N7_FINANCE_REVIEW_{req.decision}", f"n7_assessment:{a.assessment_id}",
                        {"review_id": review_id, "approval_id": ev.approval_id,
                         "assessment_sha256": a.assessment_sha256,
                         "dossier": {"status": dossier.status, "artifact": f"{dossier.artifact_id}@{dossier.revision}",
                                     "codes": dossier.violated_codes} if dossier else None})
        if dossier and dossier.status == "RELEASED":
            self._notify(t, project_id, "N7_DOSSIER_RELEASED", {"artifact": f"{dossier.artifact_id}@{dossier.revision}",
                                                               "assessment_sha256": a.assessment_sha256})
        return rv

    def _release(self, p: Principal, a: N7Assessment, review_id: str) -> N7Dossier:
        t = p.tenant_id
        payload = self._payload(t, a, review_id, p.principal_id)
        aid = f"FIN-{a.project_id}-N6"
        sha = sha256_hex(canonical_json(payload))
        with self.db.session() as s:
            top = Repository(s).latest_revision(t, aid)
            rev = _next_revision(top.revision if top else None, top.payload_sha256 if top else None, sha)
        art = Artifact(tenant_id=t, project_id=a.project_id, artifact_id=aid, artifact_type="FINANCE_DOSSIER",
                       source_id=a.pinned["release_source_id"], processing_purpose="COMMERCIAL",
                       release_stage="CONCEPT" if a.synthetic_draft else "PROTOTYPE", revision=rev,
                       synthetic=a.synthetic_draft, source_sha256=sha, payload=payload,
                       source_artifact_ids=[a.pinned["sourcing_ref"], a.pinned["bom_ref"], a.pinned["prd_ref"]])
        res = self.pipeline.evaluate(self._svc(p), EvaluateRequest(artifact=art, origin_node="N7",
                                                                   requested_destinations=["N6"]))
        d = res.decision
        rev = res.canonical_artifact.revision if res.canonical_artifact else rev
        base = dict(dossier_id=payload["dossier_id"], tenant_id=t, project_id=a.project_id,
                    assessment_id=a.assessment_id, review_id=review_id, artifact_id=aid, revision=rev,
                    n0_decision=d.decision, violated_codes=sorted({v.code for v in d.violated_rules}),
                    payload_sha256=sha, payload=payload, released_by=p.principal_id, released_at=self.clock())
        if d.decision != "PASS":
            dossier = N7Dossier(**base, status="REFUSED", reason=f"N0 decision {d.decision}: {d.explanation}"[:1000])
        else:
            try:
                with self.db.session() as s:
                    repo = Repository(s)
                    ap = record_approval(repo, p, ApprovalRequest(
                        artifact_id=aid, exact_revision=rev, scope="RELEASE", decision="APPROVED",
                        reason=f"N7 finance dossier for N6 commercial review ({a.assessment_sha256[:16]})"),
                        self.clock(), self.store)
                    m = release_handoff(repo, p, HandoffReleaseRequest(
                        artifact_id=aid, revision=rev, source_node="N7", target_nodes=["N6"],
                        approval_id=ap.approval_event.approval_id), self.clock())
                dossier = N7Dossier(**base, status="RELEASED", manifest_id=m.manifest_id,
                                    reason=f"nonbinding finance dossier released to N6 via N0 manifest {m.manifest_id}")
            except N0Error as err:
                dossier = N7Dossier(**base, status="REFUSED", reason=f"{err.code}: {err.message}"[:1000])
        with self.db.session() as s:
            s.add(N7DossierRow(dossier_id=dossier.dossier_id, tenant_id=t, project_id=a.project_id,
                               assessment_id=a.assessment_id, status=dossier.status, record=dump(dossier)))
            if dossier.status == "RELEASED":
                Repository(s).add_edge(t, f"n7_assessment:{a.assessment_id}", f"artifact:{aid}@{rev}",
                                       "HANDED_OFF_AS", node="N6")
        return dossier

    # ==========================================================================================
    # report / handoff / feedback / health
    # ==========================================================================================
    def current_dossier(self, tenant: str, project_id: str) -> Optional[dict]:
        """The newest RELEASED dossier for the project with its live status (LIVE / STALE), re-verified
        against N0 (manifest to N6, stored payload hash) on every call."""
        released = [d for d in self._dossiers(tenant, project_id) if d.status == "RELEASED"]
        if not released:
            return None
        d = released[-1]
        rows = self._assessments(tenant, project_id)
        a = next(x for x in rows if x.assessment_id == d.assessment_id)
        reasons = self.stale_reasons(tenant, a, rows[-1].assessment_id)
        with self.db.session() as s:
            repo = Repository(s)
            row = repo.get_artifact(tenant, d.artifact_id, d.revision)
            manifest = next((m for m in reversed(repo.releases(tenant, d.artifact_id, d.revision))
                             if m.status == "RELEASED" and "N6" in m.target_nodes), None)
            blob = repo.find_blob(tenant, row.payload_sha256, "PAYLOAD") if row else None
            ok = bool(row and manifest and blob and manifest.payload_sha256 == row.payload_sha256 and
                      sha256_hex(self.store.get(blob.bucket, blob.object_key)) == row.payload_sha256)
        if not ok:
            reasons.append("N0 release manifest or stored payload hash does not verify")
        versions = [x.revision for x in released]
        return {"artifact_id": d.artifact_id, "revision": d.revision, "version": versions.index(d.revision) + 1,
                "manifest_id": d.manifest_id, "payload_sha256": d.payload_sha256, "dossier_id": d.dossier_id,
                "assessment_id": d.assessment_id, "assessment_sha256": d.payload["assessment_sha256"],
                "status": "STALE" if reasons else "LIVE", "stale_reasons": reasons, "payload": d.payload,
                "binding": False}

    def handoff(self, tenant: str, project_id: str) -> dict:
        cur = self.current_dossier(tenant, project_id)
        history = [{"artifact": f"{d.artifact_id}@{d.revision}" if d.revision else d.artifact_id,
                    "status": d.status, "n0_decision": d.n0_decision, "violated_codes": d.violated_codes,
                    "assessment_id": d.assessment_id, "released_at": d.released_at.isoformat()}
                   for d in self._dossiers(tenant, project_id)]
        n6 = self.state.n6c.consumption(tenant, project_id) if cur else None
        return {"schema_version": "N7Handoff.v1", "project_id": project_id, "target": "N6", "binding": False,
                "nonbinding_scope": NONBINDING_FINANCE_LABEL, "funding_label": SIMULATED_FUNDING_LABEL,
                "current": cur, "history": history, "n6": n6,
                "status": "NONE" if cur is None else cur["status"]}

    def report(self, tenant: str, project_id: str) -> dict:
        a = self._latest(tenant, project_id)
        reasons = self.stale_reasons(tenant, a, a.assessment_id)
        with self.db.session() as s:
            fb = [r.record for r in s.scalars(select(N7FeedbackRow).where(N7FeedbackRow.tenant_id == tenant,
                                                                          N7FeedbackRow.project_id == project_id)
                                              .order_by(N7FeedbackRow.created_at))]
        return {"schema_version": "N7FinancialDossierReport.v1", "title": "N7 Financial Dossier",
                "project_id": project_id, "nonbinding_scope": NONBINDING_FINANCE_LABEL,
                "funding_label": SIMULATED_FUNDING_LABEL, "assessment": dump(a),
                "live_status": "STALE" if reasons else "CURRENT", "stale_reasons": reasons,
                "reviews": [dump(r) for r in self._reviews(tenant, a.assessment_id)],
                "handoff": self.handoff(tenant, project_id), "feedback": fb,
                "assessments": [{"assessment_id": x.assessment_id, "state": x.state, "case_ref": x.case_ref,
                                 "assessment_sha256": x.assessment_sha256, "created_at": x.created_at.isoformat()}
                                for x in self._assessments(tenant, project_id)],
                "audit_trail": self._events(tenant, project_id),
                "integrations": {"bank": None, "erp": None, "tax_gst": None, "lender_covenants": None}}

    def feedback(self, p: Principal, project_id: str, req: FeedbackRequest) -> N7FeedbackRecord:
        t = p.tenant_id
        a = next((x for x in self._assessments(t, project_id) if x.assessment_sha256 == req.assessment_sha256), None)
        if a is None:
            raise N0Error(404, "ASSESSMENT_NOT_FOUND", "no assessment of this project has that SHA-256")
        rec = N7FeedbackRecord(**req.model_dump(), feedback_id=new_id("N7F"), tenant_id=t, project_id=project_id,
                               assessment_id=a.assessment_id, author=p.principal_id, recorded_at=self.clock())
        with self.db.session() as s:
            s.add(N7FeedbackRow(feedback_id=rec.feedback_id, tenant_id=t, project_id=project_id,
                                assessment_id=a.assessment_id, record=dump(rec)))
            self._event(s, t, project_id, f"assessment:{a.assessment_id}", f"FEEDBACK_{req.kind}", p.principal_id,
                        feedback_id=rec.feedback_id, field=req.field)
            self._audit(s, p, "N7_FEEDBACK_RECORDED", f"n7_assessment:{a.assessment_id}",
                        {"feedback_id": rec.feedback_id, "kind": req.kind, "field": req.field})
        return rec

    def on_handoff_status(self, tenant: str, handoff_id: str, status: str, reason: str) -> None:
        touched: set[str] = set()
        with self.db.session() as s:
            for row in s.scalars(select(N7AssessmentRow).where(N7AssessmentRow.tenant_id == tenant)):
                if row.record.get("pinned", {}).get("handoff_id") == handoff_id:
                    self._event(s, tenant, row.project_id, f"assessment:{row.assessment_id}", f"N5_{status}",
                                f"svc-n7@{tenant}", reason=reason)
                    touched.add(row.project_id)
        for pid in touched:
            self._notify(tenant, pid, "N5_HANDOFF_" + status, {"handoff_id": handoff_id, "reason": reason})

    def health(self) -> dict:
        s = self.settings
        return {"status": "ok", "node": "N7", "version": N7_FINANCE_VERSION, "engine_version": engine.ENGINE_VERSION,
                "policy": {"min_contribution_margin_pct": str(s.min_contribution_margin_pct),
                           "default_target_margin": str(s.default_target_margin)},
                "authorities": {"math": "Decimal engine (app.n7.engine + app.rules)",
                                "gating": "rule-based guardrails (N7.5) + N0 FINANCE_DOSSIER policy"},
                "funding": "SIMULATED only — no bank verification",
                "integrations": {"bank": None, "erp": None, "tax_gst": None, "lender_covenants": None},
                "models_at_runtime": [], "nonbinding_scope": NONBINDING_FINANCE_LABEL}


__all__ = ["FinanceService", "APPROVER_ROLE"]
