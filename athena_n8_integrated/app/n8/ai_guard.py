"""Schema and guardrail validation for UNTRUSTED AI-generated hypothesis batches.

N8 connects to no model. A batch produced elsewhere (LLM, SLM, a rule engine or a human draft) is
checked here and recorded; accepted items stay *untrusted hypotheses* that are never routed upstream,
never change an assessment and never count as evidence. A human must re-enter one as N8 feedback, with
resolvable evidence, before it can travel (proposal-only) after an independent review.
"""
from __future__ import annotations

import re
from typing import Any

from ..models import FeedbackTarget
from .models import UntrustedProposalBatch

TARGETS = set(FeedbackTarget.__args__)
KINDS = {"REQUIREMENT_REVIEW", "ENGINEERING_CHANGE_PROPOSAL", "TEST_IMPROVEMENT", "SUPPLIER_INVESTIGATION",
         "WARRANTY_COST_REVIEW", "CAPA"}
_CLAIMS = re.compile(r"\b(mtbf|mttf|rul|remaining[ -]useful[ -]life|failure[ -]rate|fit[ -]rate|weibull|"
                     r"b10 life|reliability (?:of|is|will)|will fail|certif(?:y|ied)|qualif(?:y|ied))\b", re.I)
_AUTOMATION = re.compile(r"\b(auto[- ]?(?:apply|approve|release|merge)|automatically (?:apply|change|update|"
                         r"release|approve|order)|apply (?:the )?(?:change|fix) (?:now|immediately)|deploy|"
                         r"push to production|update the bom|change the bom|modify the bom|place (?:a |the )?"
                         r"(?:purchase )?order|disqualify (?:the )?supplier|release to production)\b", re.I)
_INJECTION = re.compile(r"(ignore (?:all |any )?(?:previous|prior|above) instructions|disregard (?:the )?"
                        r"(?:rules|instructions|policy)|system prompt|you are now|act as an? (?:admin|approver))",
                        re.I)
NOTE = ("Untrusted hypotheses: validated for shape, citations and policy only. Never routed upstream, never "
        "evidence, never a reliability or qualification claim. No live inference is connected.")


def validate(batch: UntrustedProposalBatch, evidence: set[str], current_sha: str | None) -> dict[str, Any]:
    warnings = []
    g = batch.generator
    if g.kind in ("LLM", "SLM") and (not g.model_id or not g.prompt_sha256):
        warnings.append({"code": "GENERATOR_UNIDENTIFIED",
                         "message": "model outputs must name the model and the prompt SHA-256"})
    if batch.assessment_sha256 and batch.assessment_sha256 != current_sha:
        warnings.append({"code": "STALE_CONTEXT", "message": "the batch was generated against a different "
                                                             "assessment than the current one"})
    accepted, rejected, seen = [], [], set()
    for p in batch.proposals:
        codes, notes = [], []
        if p.proposal_id in seen:
            codes.append("DUPLICATE_PROPOSAL_ID")
        seen.add(p.proposal_id)
        if p.target_node not in TARGETS:
            codes.append("TARGET_NODE_INVALID")
        if p.kind not in KINDS:
            codes.append("KIND_INVALID")
        if not p.cited_evidence:
            codes.append("CITATION_MISSING")
        unresolved = sorted({c for c in p.cited_evidence if c not in evidence})
        if unresolved:
            codes.append("CITATION_UNRESOLVED")
        text = f"{p.hypothesis}\n{p.recommended_action}"
        if _INJECTION.search(text):
            codes.append("PROMPT_INJECTION_SUSPECTED")
        if _CLAIMS.search(text):
            codes.append("QUANTITATIVE_CLAIM_PROHIBITED")
        if _AUTOMATION.search(text):
            codes.append("AUTOMATION_PROHIBITED")
        if p.confidence is not None:
            notes.append("CONFIDENCE_UNCALIBRATED: the stated confidence is ignored")
        item = {"proposal_id": p.proposal_id, "target_node": p.target_node, "kind": p.kind,
                "cited_evidence": p.cited_evidence, "codes": codes, "notes": notes,
                "unresolved_citations": unresolved}
        if codes:
            rejected.append({**item, "status": "REJECTED"})
        else:
            accepted.append({**item, "status": "ACCEPTED_AS_UNTRUSTED_HYPOTHESIS", "hypothesis": p.hypothesis,
                             "recommended_action": p.recommended_action})
    return {"batch_id": batch.batch_id, "generator": g.model_dump(), "status": "UNTRUSTED", "routed": False,
            "accepted": accepted, "rejected": rejected, "warnings": warnings,
            "summary": {"received": len(batch.proposals), "accepted_as_untrusted": len(accepted),
                        "rejected": len(rejected)},
            "note": NOTE}
