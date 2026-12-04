# N8 training & dataset guidance

N8 trains nothing and runs no model. `/v1/n8/projects/{pid}/training-readiness` answers a narrower
question: is this project's *production* data complete and licensed enough to begin dataset curation?
The answer is `READY_FOR_DATASET_CURATION` or `NOT_READY`, never "a model is trained".

## 1. Readiness criteria (defaults, `N8_*` settings)

| Criterion | Default |
|---|---|
| distinct production units | 200 |
| production units with accepted telemetry | 100 |
| accepted production readings (N8 checks + N0 gate) | 50 000 |
| failure labels with ≥ `min_confirmed_failures_per_label` CONFIRMED affected units | 1 label at ≥ 20 units |
| every production source grants `MODEL_TRAINING` in N0 | required |

Records that never count:

- synthetic records (reported as `synthetic_records_excluded`);
- rejected readings and cases;
- batches refused by N0;
- `REPORTED`, `UNDER_DIAGNOSIS` and `NO_FAULT_FOUND` cases.

## 2. Dataset construction rules (for a future, separate pipeline)

1. **Provenance first.** Every example keeps:
   - the N8 batch id;
   - the vendor-file SHA-256;
   - the N0 decision id;
   - the cohort SHA-256.

   When rights are revoked, the examples can be found and removed.
2. **Split by unit and by build lot, never by reading.** Readings of one unit are highly correlated.
   Hold out whole lots to test generalisation across component populations.
3. **Labels come only from diagnostics.** Only CONFIRMED cases with diagnostic evidence count.
   NO_FAULT_FOUND is a separate class and is not a negative. Telemetry threshold anomalies are
   *provisional* and must never be used as failure labels.
4. **Censoring is explicit.** Units without a failure are right-censored at their last operating-hours
   reading, not labelled "healthy forever". Any time-to-event model must handle censoring. N8 itself
   provides no RUL.
5. **Units are canonical.** Use the stored `canonical_value` / `canonical_unit` (exact Decimal
   conversion), never the raw vendor units.
6. **Synthetic data stays out of evaluation.** Synthetic cohorts may be used to test pipelines
   (schemas, joins). They must never appear in training or evaluation metrics reported as real.

## 3. Evaluation guidance (when a model is eventually built elsewhere)

- Metrics must be calibrated (reliability diagrams) and reported per build lot and per supplier lot.
- Any output re-entering ATHENA is an untrusted hypothesis batch (`UntrustedProposalBatch`). It is
  validated by `ai-proposals/validate` and promoted only by a human through `N8Feedback`, with
  resolvable evidence, after an independent review.
- No model output may be presented as a failure rate, MTBF, RUL or qualification. N0 BLOCKs feedback
  carrying such claims (`N0-LCF-002`).

## 4. AI hypothesis batches (current capability)

`POST /v1/n8/projects/{pid}/ai-proposals/validate` accepts batches produced elsewhere. It checks:

- target node and kind;
- that citations resolve to project evidence (serials, observation / case ids, anomaly ids, lot keys,
  artifact refs);
- quantitative reliability claims;
- automation verbs;
- prompt-injection markers;
- generator identity (model id and prompt SHA-256).

Accepted items stay `ACCEPTED_AS_UNTRUSTED_HYPOTHESIS`, with `routed: false`. A stated confidence is
ignored as uncalibrated.
