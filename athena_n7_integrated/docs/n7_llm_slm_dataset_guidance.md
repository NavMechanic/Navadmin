# N7 LLM / SLM / dataset guidance (future extensions; not runtime dependencies)

N7 ships with **no model at runtime**. `/v1/n7/health` reports `models_at_runtime: []`.

- The **Decimal engine** (`app/n7/engine.py`, with the shared helpers in `app.rules`) is the only
  authority for figures.
- The **rule-based guardrails** (N7.5 and N0-FIN-001..011) are the only authority for gating.

This document describes how assistive models *could* be added later without weakening those
authorities.

## 1. Non-negotiable boundaries

1. A model never produces a number that enters a calculation without a human confirming it as a case
   input. It never decides a state, a review or a release.
2. Model output is always labelled as such, stored with its model id, prompt hash and input hashes, and
   excluded from the assessment hash unless an analyst re-enters it as an ordinary input.
3. External LLM calls go through N0's existing LLM adapter. Its gates apply:
   - the source has rights;
   - PII is redacted;
   - the output is schema-validated;
   - the output carries evidence spans;
   - the call has a cost estimate.

   A source that does not permit external processing never reaches a model.
4. No customer PII, bank data or unredacted supplier pricing goes into prompts or training data
   unless the source's N0 rights allow it.

## 2. Candidate extensions

| Extension | Input | Output | Gate |
|---|---|---|---|
| **SLM document extraction** | supplier invoices, EMS / freight quotations, NRE estimates (PDF / XLSX via N0 parsing) | *draft* `N7IncrementalCost` / `N7ManufacturingCost` entries with evidence spans | analyst confirms each entry; evidence kind `DOCUMENT_SHA256` with the file hash |
| **LLM narrative drafting** | the stored assessment JSON only | a short dossier narrative (drivers of margin, cash low point, stress sensitivity) | labelled "generated summary"; figures shown beside it come from the record, not the text; regenerated on every new assessment |
| **Predictive risk scoring** | historical cases, payment delays, cost overruns | an *advisory* probability (e.g. customer delay > 30 days) | displayed next to the deterministic stress test; may *suggest* stress assumptions, never change the state |

## 3. Dataset curation

**Sources (already captured, append-only).**

- `n7_cases`: submitted inputs.
- `n7_assessments`: deterministic outputs and findings.
- `n7_reviews`: human decisions and reasons.
- `n7_feedback`: field-level corrections (`field`, `original_value`, `corrected_value`, `reason`).
- `n6_assessments`: the commercial outcome.

**Admission rules for any training / evaluation set.**

- Use only tenants and sources whose N0 `permitted_use` includes model training. Respect N0
  feedback-training gates.
- Exclude synthetic drafts from "real" sets, and label them in synthetic sets.
- Pseudonymise customer and supplier ids. Drop free-text notes unless reviewed.
- Freeze the snapshot. Record the assessment hashes it contains, so every example is traceable and
  removable when rights are revoked.

**Splits and evaluation.**

- Split by project, never by row, so the same project cannot leak across splits.
- Extraction: field-level exact match on amounts (Decimal string equality) and category accuracy. The
  release threshold is set per field. Amounts must be 100 % exact or abstain.
- Narrative: every number in the text must match the record (automatic check). Otherwise the narrative
  is discarded.
- Risk scoring: calibration (reliability curve) and AUC on a time-forward holdout. The score stays
  advisory whatever the result.

## 4. Operating model

- Every model integration is behind a configuration flag, off by default, with the provider listed
  in `/v1/n7/health` when on.
- Shadow mode first: model suggestions are logged next to analyst inputs, and agreement is measured
  before any UI exposure.
- Rollback means disabling the flag. Because models never feed the engine directly, no assessment
  needs recomputation.
