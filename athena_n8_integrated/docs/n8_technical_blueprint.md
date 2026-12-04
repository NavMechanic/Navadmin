# N8 technical blueprint

## 1. Closed loop

```
N2 PRD (requirements) ──► N3 BOM_RELEASE ──► N5 SOURCING_HANDOFF ──► N7 FINANCE_DOSSIER (warranty allowance)
        ▲                     │   ▲                 │   ▲                       │   ▲
        │                     │   │                 │   │                       │   │
        │        N4 VERIFICATION_RELEASE ─┐         │   │                       │   │
        │                     ▼           ▼         ▼   │                       ▼   │
        │              ┌─────────────── N8 cohort (genealogy) ───────────────┐      │
        │              │  vendor files: telemetry ──► N0 TELEMETRY_BATCH gate │      │
        │              │                 warranty / RMA                       │      │
        │              │  analyze (engine) → assessment (SHA-256 sealed)      │      │
        │              │  lifecycle_reviewer quotes the hash (separate key)   │      │
        │              └──────────────┬───────────────────────────────────────┘      │
        │                             ▼                                              │
        │            N0 LIFECYCLE_FEEDBACK (recomputed, proposal-only), one per target│
        └──── N2 ◄──── N3 ◄──── N4 ◄──── N5 ◄────────────────────────────────── N7 ◄──┘
                       (proposals only — each node decides in its own change control)
```

N8 reads upstream state; it never writes upstream records. The only outbound path is an N0 release
manifest addressed to one node.

## 2. Components and authority

| Component | Responsibility | Authority |
|---|---|---|
| `engine.py` | pure N8.1–N8.6 functions: reading / case checks, genealogy, anomalies, cohort grouping, warranty summary, state, proposals | **sole authority** for N8 findings, state and proposals |
| `app/rules.py` (N0) | `to_canonical` (exact Decimal units), `unique_affected_units`, `observed_proportion_pct`, `cost_to_allowance_pct`, `threshold_deviation`; TELEMETRY_BATCH and LIFECYCLE_FEEDBACK policies | **sole authority** for gating decisions |
| `lifecycle.py` | input pinning and verification (N3 BOM, N5 handoff, N4 releases, N7 context, sources), persistence, hashing, stale detection, review, N0 submission, views | orchestration only |
| `ai_guard.py` | validation of untrusted hypothesis batches | advisory, never routed |
| `service.py` | N4 VERIFICATION_RELEASE intake (VERIFIED unit records, monitors) | existing receiver |

## 3. Data model (append-only, migration 0007)

| Table | Content |
|---|---|
| `n8_cohorts` | cohort request (units, lots, build records, thresholds), BOM / N5 refs, `data_origin`, SHA-256 |
| `n8_cohort_units` | (tenant, serial) → cohort. The primary key enforces one cohort per serial. |
| `n8_import_batches` | telemetry / warranty batch: every record with status and codes, N0 decision, vendor-file SHA-256 |
| `n8_assessments` | pinned inputs, genealogy, telemetry, warranty, cohort grouping, N7 context, findings, proposals, `assessment_sha256` |
| `n8_reviews` | reviewer, decision, approval event, released packages |
| `n8_feedback_packages` | per-target LIFECYCLE_FEEDBACK payload, N0 decision, manifest |
| `n8_human_feedback` | CAPA / recommendations with evidence resolution |
| `n8_ai_validations` | untrusted-batch validation reports |
| `n8_lifecycle_events` | the audit trail (created, imported, analyzed, superseded, feedback, review) |

Tables inherited from the minimal receiver are `n8_intakes`, `n8_units` and `n8_monitors`
(migration 0004). Database triggers refuse UPDATE and DELETE on every table.

## 4. Pinning and staleness

An assessment pins these inputs:

- the cohort SHA-256;
- the BOM and N5 refs;
- the imported batch ids;
- the N7 allowance reference and assessment hash;
- the N4 link results;
- the sources.

It is stale when any of these is true:

- a newer assessment exists;
- a batch was imported after the analysis;
- N3 revised the BOM;
- the N7 context changed;
- the source is no longer APPROVED.

Stale assessments cannot be reviewed (`STALE_REVIEW`), and released packages turn `STALE` in
`/handoff`.

## 5. Review and release

1. The reviewer is a `lifecycle_reviewer`: the approver key, or a JWT reviewer. The reviewer must not
   be any of these people: the cohort author, an importer, the analyst or a feedback author.
2. The review quotes the exact current `assessment_sha256`. The stored record must still match its
   hash. Only one review per assessment is allowed. BLOCK and REWORK assessments cannot be approved.
3. An `EVIDENCE_ATTESTATION` approval is appended for `n8-assessment:{id}`.
4. For each target node with proposals (engine proposals plus validated human feedback), a
   `LIFECYCLE_FEEDBACK` payload is built from the stored assessment and submitted as `svc-n8`:
   - purpose `CLOSED_LOOP_FEEDBACK`;
   - CONCEPT stage if synthetic, otherwise PILOT;
   - BOM pinned.

   N0 recomputes it. On PASS, the reviewer records the RELEASE approval and an N0 manifest to that
   node only.

## 6. Synthetic / production separation

| Layer | Mechanism |
|---|---|
| Source | `data_origin` must be SYNTHETIC for a synthetic cohort and REAL for production; MIXED is refused |
| Cohort and batches | every record carries `data_origin`; a batch must match its cohort |
| Diagnostics | `SIMULATED_CONFIRMED` only in synthetic batches; `CONFIRMED` only in production batches |
| N0 artifacts | `synthetic=true` and CONCEPT stage for synthetic telemetry and feedback; N0-TEL-005 / N0-LCF-003 / N0-SYN-* block mislabelling |
| Outputs | `evidence_class`, `data_label` ("fabricated arithmetic …"), INFO `SYNTHETIC_DEMONSTRATION`; training readiness excludes synthetic records |

## 7. Security

- JWT or static bearer on every endpoint.
- Two separate demo keys, hashed in memory, with disjoint roles.
- Tenant-scoped queries, so other tenants get 404.
- Untrusted labels (serials, symptoms, hypotheses) are stored as data and rendered with
  `textContent` in the dashboard.
- AI text is scanned for prompt-injection markers and is never executed or routed.

## 8. Extension points (not implemented)

- **Live MQTT / OPC UA / MES collectors** would land files (or signed batches) into the same import
  contract. N0 would gain a source per collector, and `transport` stays `FILE_IMPORT` at the gate.
- **RUL or reliability models** would need production data that passes `/training-readiness`, rights
  with `MODEL_TRAINING`, and their own validated N0 artifact type. N8 would show their outputs as
  advisory only.
- **LLM hypothesis generation** would run outside N8 and submit `UntrustedProposalBatch` documents.
