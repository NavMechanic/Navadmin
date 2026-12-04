# ATHENA N8 — Production Telemetry, Product Genealogy & Lifecycle Intelligence

N8 is the last node in the ATHENA reference architecture. It closes the lifecycle loop: it connects
manufacturing genealogy, structured telemetry, warranty / RMA service failures and reviewed
engineering feedback back to the upstream nodes. Every step is governed by the N0 Data Quality
Gateway.

| Stage | What it does |
|---|---|
| **N8.1 Genealogy** | Records each unit's serial, build lot, design revision, build record and the component lots fitted to it. Lots are matched to the pinned N3 BOM (populated line, exact MPN), to the N5-sourced supplier, and to N4 VERIFICATION_RELEASE test evidence (unit-level or design-level link). |
| **N8.2 Telemetry** | Imports structured readings from files only. Each reading is checked for a known serial, a unit matching the quantity's dimension (exact Decimal conversion, e.g. mV → V), a clock check (time zone, not after receipt, not before build) and duplicates (same id, or same serial / sensor / instant). Accepted readings then pass N0's **TELEMETRY_BATCH** quality gate. |
| **N8.3 Warranty / RMA** | Checks failure-label vocabulary, duplicate case id, duplicate claim (same unit and label within 30 days), operating hours ≤ hours since build, claim after build, currency, and diagnostic labels (`SIMULATED_CONFIRMED` in synthetic batches only, `CONFIRMED` in production only). Counts unique affected units and service cost. |
| **N8.4 Anomaly & risk** | Flags threshold deviations as **provisional** anomalies, excludes duplicates, and groups units by build lot and component lot. Results are count ratios with no significance claimed. |
| **N8.5 Policy** | Deterministic rules decide `BLOCK` > `REWORK` > `READY_FOR_LIFECYCLE_REVIEW`. Synthetic and production data are kept strictly apart. |
| **N8.6 Closed-loop feedback** | Deterministic proposals go to N2 (requirement review), N3 (engineering change proposal), N4 (test improvement), N5 (supplier investigation) and N7 (warranty-cost review), together with evidence-checked human CAPA. After an independent review, each target receives an N0-checked, **proposal-only** `LIFECYCLE_FEEDBACK`. |

> **Boundaries — please read.**
>
> - **No live ingestion.** N8 has no MQTT, OPC UA or MES connection: `transport` other than
>   `FILE_IMPORT` is refused by N8 (422 `LIVE_INGESTION_PROHIBITED`) and BLOCKed by N0 (`N0-TEL-007`).
> - **No AI model at runtime.** N8 runs no live inference and trains no RUL or reliability model.
>   AI hypothesis batches are validated as untrusted input and are never routed (see below).
>   `/training-readiness` only reports whether the *data* is ready for dataset curation.
> - **No qualification claims.** N8 performs no physical field-reliability validation and no real
>   engineering qualification. Every assessment, report and feedback package carries
>   `engineering_qualification: NOT_ASSESSED`, and N0 BLOCKs feedback that claims a failure rate,
>   MTBF, RUL or qualification (`N0-LCF-002`).
> - **No automated upstream mutation.** Feedback is proposal-only: `proposal_only: true` and
>   `auto_apply: false`, enforced by N0 (`N0-LCF-001`). N8 never changes an N2 PRD, an N3 BOM, an N4
>   plan, an N5 supplier or an N7 assessment; the tests assert this.
> - **Synthetic data stays separate.** Synthetic demonstration data and production evidence are
>   separated in every schema (`data_origin`), API response, N0 artifact (`synthetic`, CONCEPT
>   stage) and report (`evidence_class`, the "fabricated arithmetic" label). They are never mixed:
>   - the source's `data_origin` must match the cohort (MIXED sources are refused);
>   - batches must match the cohort;
>   - N0 BLOCKs mislabelled telemetry or feedback (`N0-TEL-005`, `N0-LCF-003`).
> - **Separate demo authorization.** This line already uses JWT, so the separate keys are added on
>   top of it:
>   - `N0_DEMO_API_KEY` and `N0_APPROVER_KEY` (both set, different, at least 16 characters) become two
>     static bearer identities in `N0_DEMO_TENANT` (default `demo`);
>   - the demo key is a `lifecycle_analyst`: it can create cohorts, import, analyze and give
>     feedback, but **cannot review**;
>   - the approver key is a `lifecycle_reviewer`: it can review, but **cannot import or analyze**;
>   - the reviewer must not have prepared anything (cohort, import, analysis or feedback);
>   - JWT identities work alongside the keys.

## Layout

```
app/n8/models.py      the 11 N8 schemas + record schemas; data_origin everywhere; Decimal
app/n8/engine.py      pure engine N8.1–N8.6 (no I/O, clock or model); shared N0 helpers for every number
app/n8/lifecycle.py   LifecycleService: cohorts, imports (N0 gate), analyze, review → N0 releases, views
app/n8/ai_guard.py    untrusted AI hypothesis validation (citations, claims, automation, injection)
app/n8/db.py          append-only lifecycle tables (+ migration 0007)
app/n8/service.py     intake of N4 VERIFICATION_RELEASEs (kept from the minimal receiver)
app/n8/router.py      the 15 /v1/n8 endpoints
app/rules.py (N0)     TELEMETRY_BATCH (N0-TEL-001..007) and LIFECYCLE_FEEDBACK (N0-LCF-001..007) policy,
                      to_canonical / unique_affected_units / observed_proportion_pct / cost_to_allowance_pct
app/static/index.html /mvp dashboard (formerly mvp.html) with the N6 v2 and N8 sections
scripts/smoke_n8.py   synthetic 4-unit 24 V cohort end to end (demo key + approver key)
RELEASE_MANIFEST.sha256, scripts/verify_release.py   SHA-256 release verification
```

## Contracts

| Input | N8 processing & validation | Output |
|---|---|---|
| Component genealogy (`UnitGenealogy`, `ComponentLot`) | serial uniqueness; BOM line / exact MPN; lot; design revision vs BOM; N5 supplier | traceable unit genealogy (`traceable_units`, per-unit codes) |
| Manufacturing information (`ManufacturingRecord`) | build-record hash; EMS supplier APPROVED in N5; build date not in the future | production evidence status (`BUILD_RECORD_VERIFIED` / `_UNVERIFIED` / `SYNTHETIC_DEMONSTRATION`) |
| Telemetry records (`TelemetryBatch`, `TelemetryObservation`) | serial, unit + dimension, clock, duplicates; N0 TELEMETRY_BATCH gate; thresholds | signal findings: provisional anomalies, rejection counts |
| N4 test references | N0 PASS VERIFICATION_RELEASE, current revision, released to N8, VERIFIED, same design revision, not synthetic for production | test-evidence linkage (`UNIT_LEVEL` / `DESIGN_LEVEL` / `NONE`) |
| Warranty / RMA cases (`WarrantyBatch`, `WarrantyCase`) | label vocabulary, duplicate case / claim, operating hours, claim date, diagnostic label vs origin, evidence | service-failure summary (unique affected units, NFF, open cases, cost) |
| N7 financial context | warranty allowance from the reviewed (or flagged unreviewed) N7 assessment; currency | warranty-cost review proposal (cost-to-allowance %, review only) |
| Human feedback (`N8Feedback`) | every evidence ref must resolve to project records; current, unreviewed assessment | CAPA / engineering recommendation, routed only after independent review |
| AI hypotheses (`UntrustedProposalBatch`, `AIProposal`) | schema, target / kind, citations resolve, no quantitative reliability claims, no automation, no prompt injection | validation report (`UNTRUSTED`, `routed: false`) |
| Review (`N8Review`) | exact assessment SHA-256, separate `lifecycle_reviewer`, not stale, not BLOCK / REWORK | one N0-released LIFECYCLE_FEEDBACK per target node |

The 11 required schemas live in `schemas/` as `n8_<name>.schema.json`; their titles are the
contract names:

- `CohortCreate`, `UnitGenealogy`, `ComponentLot`
- `TelemetryBatch`, `TelemetryObservation`
- `WarrantyBatch`, `WarrantyCase`
- `N8Review`, `N8Feedback`
- `AIProposal`, `UntrustedProposalBatch`

Record schemas sit alongside them:

- `n8_cohort_record`, `n8_import_batch_record`, `n8_assessment_record`, `n8_review_record`,
  `n8_feedback_record`
- `n8_verified_unit_record`, `n8_monitor`, `n8_intake`
- N0 `payloads/TelemetryBatchPayload.v1` and `payloads/LifecycleFeedbackPayload.v1`

The combined spec is `schemas/openapi_combined_n0_n8_n6v2.json`.

## Guardrails

| Condition | Result |
|---|---|
| Design revision ≠ BOM; MPN not on the BOM / wrong MPN on a line; BOM superseded; cohort source no longer APPROVED | BLOCK |
| Missing component lot for a BOM line; supplier ≠ N5-sourced; invalid N4 reference; production unit without N4 link; production build record with an unapproved EMS; build date in the future | REWORK |
| Telemetry rejected for serial / unit / clock; N0 refused a telemetry batch; no accepted telemetry | REWORK |
| Warranty cases rejected for serial / hours / date / label / currency; CONFIRMED without diagnostic evidence | REWORK |
| Duplicates excluded; provisional anomalies; lot concentration; cost over allowance; synthetic demonstration; not engineering qualification | INFO |
| Live transport; production batch into a synthetic cohort (or the reverse); duplicate vendor file; `received_at` in the future | rejected (422 / 409) |
| Duplicate serial / cohort; serial already in another cohort; threshold unit wrong; requirement not in the PRD; source origin mismatch | rejected (422 / 409) |
| Review of a superseded or stale assessment (new imports, BOM revision, N7 change, source revoked); duplicate review; self-review | rejected (409 / 403) |

**N0 lifecycle gates** (`athena_n0_starter`, shared by every integrated repo):

- **TELEMETRY_BATCH**, rules `N0-TEL-001..007`:
  - REWORK: units, clocks, duplicates;
  - BLOCK: provenance, synthetic mislabelling, serial outside the cohort, live transport.
- **LIFECYCLE_FEEDBACK**, rules `N0-LCF-001..007`:
  - routes to N2 / N3 / N4 / N5 / N7 under purpose `CLOSED_LOOP_FEEDBACK`;
  - BLOCKs anything not proposal-only or carrying qualification / failure-rate / MTBF / RUL claims;
  - BLOCKs synthetic evidence presented as production;
  - recomputes the affected-unit count, proportion, cost total and cost-to-allowance with the shared
    helpers;
  - requires a READY state, separation of duties, evidenced proposals for that target and a pinned
    BOM.

## API (exactly 15 endpoints under `/v1/n8`)

| Method | Path | Role |
|---|---|---|
| POST | `/intake` | lifecycle_operator: N4 VERIFICATION_RELEASE → verified unit records and monitors |
| GET | `/units/{serial}` | readers: N4 records + cohort genealogy |
| GET | `/monitors` | readers |
| POST | `/projects/{pid}/cohorts` | lifecycle_analyst |
| GET | `/projects/{pid}/cohorts/{cohort_id}` | readers |
| POST | `/projects/{pid}/telemetry/import` | lifecycle_analyst |
| POST | `/projects/{pid}/warranty/import` | lifecycle_analyst |
| POST | `/projects/{pid}/analyze` | lifecycle_analyst (`{"cohort_id": …}`) |
| GET | `/projects/{pid}/assessment` | readers |
| POST | `/projects/{pid}/review` | lifecycle_reviewer |
| GET | `/projects/{pid}/report` | readers (internal lifecycle report, JSON export) |
| GET | `/projects/{pid}/handoff` | readers (proposal-only packages per target, LIVE / STALE) |
| POST | `/projects/{pid}/feedback` | lifecycle_analyst / lifecycle_reviewer |
| POST | `/projects/{pid}/ai-proposals/validate` | lifecycle_analyst / lifecycle_reviewer |
| GET | `/projects/{pid}/training-readiness` | readers |

Readers are `lifecycle_operator`, `lifecycle_analyst`, `lifecycle_reviewer`, `auditor`,
`test_authority` and `quality_lead`.

## Running it

```bash
cd athena_n8_integrated && pip install -r requirements.txt
python -m pytest -q                          # full N0–N8 suite
python scripts/smoke_n8.py                   # synthetic 4-unit 24 V cohort, demo key + approver key
N0_DEMO_API_KEY=… N0_APPROVER_KEY=… uvicorn app.main:app      # http://127.0.0.1:8000/mvp (N8 section)
python -m app.schema_export --check          # schemas + openapi_combined_n0_n8_n6v2.json drift check
python scripts/verify_release.py             # SHA-256 release manifest
N0_DATABASE_URL=sqlite:///./var/athena.db alembic upgrade head   # 0001 … 0008 (0008: N6 v2)
```

## Tests

`tests/test_n8_lifecycle.py` covers:

- the pure telemetry and warranty checks;
- the synthetic end-to-end cohort;
- genealogy matching (BLOCK / REWORK), cohort rejections, production evidence rules and a real
  unit-level N4 VERIFICATION_RELEASE link;
- telemetry import checks with the N0 gate, an N0 refusal, and missing thresholds;
- warranty classification and production evidence;
- the review release through N0 with no upstream mutation, separation of duties, stale and
  duplicate reviews, BLOCK and rejection;
- the separate demo / approver keys;
- N0 refusing an overstated count;
- human feedback, and AI guardrails with accepted-but-untrusted batches;
- training readiness for synthetic data and for production data with training rights;
- stale handoffs, tenant isolation, append-only tables, the 11 schemas and 15 endpoints, migration
  0007, the dashboard and the smoke script.

`tests/test_n0_sync.py` checks that the vendored N0–N5 and N7 copies are byte-identical to their
source repositories. N6 (v2, see [README_N6.md](README_N6.md)) and N8 are owned here.

## Not verified here

- PostgreSQL was not run live. Migration 0007 was exercised on SQLite (upgrade, `alembic check`,
  downgrade).
- No physical telemetry, MES, MQTT or OPC UA system and no real service-partner file was used. All
  imports are JSON files in the documented vendor contract.
- The `/mvp` N8 section was rendered in headless Chromium against captured responses. The API
  behaviour it calls is covered by the tests.
