# N8 developer sprint tasks

Two-week sprints. Every task ends green on the full N0–N8 suite, with vendored copies byte-identical.
Sprints 1–4 are **delivered here**; sprints 5–6 are proposed.

## Sprint 1 — N0 lifecycle gates (delivered)

| Task | Done when |
|---|---|
| `TELEMETRY_BATCH` and `LIFECYCLE_FEEDBACK` payload models, routing, purpose `CLOSED_LOOP_FEEDBACK` | schemas regenerated in every repo |
| N0-TEL-001..007 (units, clocks, duplicates, provenance, synthetic, pinned serials, live transport) | `athena_n0_starter/tests/test_lifecycle_artifacts.py` |
| N0-LCF-001..007 (proposal-only, claims, synthetic evidence, recompute, state, evidence, pinned BOM) | same file; all 5 targets route only to themselves |
| shared helpers `to_canonical`, `unique_affected_units`, `observed_proportion_pct`, `cost_to_allowance_pct`, `threshold_deviation` | exact Decimal, mV → V, °F / K → °C |

## Sprint 2 — genealogy and imports (delivered)

| Task | Done when |
|---|---|
| 11 N8 contracts + record schemas | titles match the contract names |
| cohort creation: sources / origin, BOM PASS and project, PRD requirement refs, N5 handoff, serial uniqueness | rejections covered |
| telemetry import: reading checks, cross-batch duplicates, N0 gate, duplicate vendor file, live transport refusal | rejection counts and N0 decision stored |
| warranty import: label, duplicate case / claim, hours, claim date, origin labels, currency | per-case status |
| append-only tables + migration 0007 | `alembic check` clean |

## Sprint 3 — assessment, review, feedback (delivered)

| Task | Done when |
|---|---|
| engine N8.1–N8.6 (genealogy, anomalies, cohort grouping, warranty, N7 comparison, policy, proposals) | synthetic reference cohort: 1 anomaly, 1 / 4 affected, 220 % of the allowance |
| N4 test linkage (UNIT_LEVEL / DESIGN_LEVEL) | real N4 release in the tests |
| review with exact hash, separation of duties, stale checks; per-target N0 release | 5 packages RELEASED; no upstream mutation |
| human feedback with evidence resolution | routed only after review |
| AI hypothesis guardrails, training readiness | untrusted, never routed; synthetic excluded |
| separate demo / approver keys | demo key cannot review; approver key cannot import |

## Sprint 4 — dashboard, smoke, docs, integrity (delivered)

- `/mvp` N8 section: generate the synthetic cohort, imports, anomalies, review, proposals, report.
- `scripts/smoke_n8.py`: the 4-unit 24 V cohort.
- README_N8, the blueprint, these tasks, training / dataset guidance and the vendor I/O contract.
- `RELEASE_MANIFEST.sha256` + `scripts/verify_release.py`.

## Sprint 5 — hardening (proposed)

- A PostgreSQL CI job for migrations 0001–0007 and the suite.
- Streaming-size imports: chunked batches of more than 50 000 readings, with records stored in object
  storage rather than inline JSON.
- Per-sensor thresholds and multi-quantity limits linked to N4 monitors (`/v1/n8/monitors`).
- Duplicate-claim windows configurable per failure label.
- An upstream "proposal inbox" view in each node, read-only, showing N8 packages addressed to it.

## Sprint 6 — governed data products (proposed)

- Field collectors (MQTT / OPC UA) that land signed files into the import contract, behind N0
  sources and rights.
- Dataset curation export when `/training-readiness` reports READY (production only, rights checked).
- Offline evaluation harness for externally generated hypothesis batches, using citation accuracy.

## Definition of done

- Decimal for every reading, cost and ratio. Each new rule has a code, an outcome, a stage and a test.
- `data_origin` on every new record. Synthetic data never reaches production evidence.
- Proposal-only: no endpoint writes to another node.
- `python -m app.schema_export --check`, `python scripts/verify_release.py` and the full suite pass.
