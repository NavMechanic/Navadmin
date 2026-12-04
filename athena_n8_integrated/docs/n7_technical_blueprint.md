# N7 technical blueprint

## 1. Position in the chain

```
N2 PRD ──► N3 design / BOM ──► N4 verification ─┐
                    │                            │ (NRE / validation evidence, N0 PASS artifacts)
                    ▼                            ▼
             N5 SOURCING_HANDOFF ─────────► N7 finance case ◄── N6 customer terms (versioned)
               (to N7, hash-verified, live)        │
                                                   ▼
                              assessment (Decimal engine, rule gates, SHA-256 sealed)
                                                   │ finance_approver quotes the exact hash
                                                   ▼
                          N0 pipeline: FINANCE_DOSSIER recomputed (N0-FIN-001..011)
                                                   │ RELEASE approval + manifest, target N6 only
                                                   ▼
                          N6 commercial review (margin / P_min on N7 adjusted cost)
```

All nodes share one database, object store, malware scanner, audit / approval hash chain and
authenticator (N0). N7 adds no outbound network calls.

## 2. Components

| Component | Responsibility | Authority |
|---|---|---|
| `app/n7/engine.py` | pure functions for N7.1–N7.5; returns cost, cash, stress, findings and state | **sole authority** for N7 figures and state |
| `app/rules.py` (N0) | shared finance helpers and the FINANCE_DOSSIER policy | **sole authority** for the release decision |
| `app/n7/finance.py` | input pinning and verification, persistence, hashing, stale detection, review, N0 submission, views | orchestration only; calculates nothing itself |
| `app/n6/commercial.py` | terms, cost-basis selection, margin / P_min via the same helpers, live reassessment status | nonbinding, internal |
| `app/static/index.html` (`mvp.html` in `athena_n7_integrated`) | operator UI; calls the API with the operator's JWTs | display only |

## 3. Data model (append-only)

| Table | Key | Content |
|---|---|---|
| `n7_cases` | case_id | the submitted case JSON, its SHA-256, the submitter |
| `n7_assessments` | assessment_id | the `N7Assessment` record, state, `assessment_sha256` |
| `n7_reviews` | review_id | reviewer, decision, approval event id, the dossier outcome |
| `n7_dossiers` | dossier_id | the N0 artifact, revision, manifest, payload and its SHA-256, RELEASED / REFUSED |
| `n7_feedback` | feedback_id | correction notes (`applied: false`) |
| `n7_finance_events` | event_id | state, supersession, review, N5-block and feedback events (the audit trail) |
| `n6_terms` | (terms_id, version, tenant) | customer price, quantity, dated receipts, terms SHA-256 |
| `n6_assessments` | assessment_id | the N6 commercial assessment, its cost basis, what it supersedes |
| `n6_commercial_events` | event_id | ASSESSED / REASSESSED / REASSESSMENT_REQUIRED / TERMS_REVISED |

These rules hold throughout:

- Database triggers refuse UPDATE and DELETE (SQLite and PostgreSQL). Migration 0006 carries a frozen
  copy of the trigger DDL.
- Every change is a new row.
- The latest row wins. Supersession is an event, never a mutation.

## 4. Pinning and staleness

An assessment pins these inputs:

- the N5 handoff artifact `ID@REV`, its payload SHA-256 and handoff id;
- the BOM and PRD refs;
- the N6 terms `ID@version` and their SHA-256;
- the release source;
- the terms author.

The assessment record is hashed with canonical JSON, excluding the hash field itself.

`stale_reasons()` is evaluated on every read and review. An assessment is stale when any of these is
true:

1. a newer assessment exists for the project;
2. N5 reports the handoff `BLOCKED` (N0 rights revocation, superseded BOM / PRD intake);
3. the N5 handoff artifact has a newer revision;
4. the N6 terms have a newer version.

A review of a stale assessment fails with `STALE_REVIEW`. A released dossier whose assessment is stale
reads `STALE` in `/handoff`, and N6 stops treating it as a cost basis. N5 handoff-status listeners
also record `N5_BLOCKED` events, and N6 commercial subscribes to N7 dossier listeners
(`N7_COSTS_CHANGED`, `N7_DOSSIER_RELEASED`, `N5_HANDOFF_*`). Both are an immediate signal on top of
the lazy, re-checked-on-read status.

## 5. Review and release

1. Role `finance_approver` (JWT). The approver must not be:
   - the assessment creator,
   - the case submitter,
   - the N6 terms author.
2. The request carries the exact current `assessment_sha256`, and the stored record must still match
   its hash (`ASSESSMENT_TAMPERED` otherwise).
3. Only one review per assessment is allowed. `BLOCK` and `REWORK` cannot be approved, but they can be
   rejected.
4. An `EVIDENCE_ATTESTATION` approval event is appended to N0's approval chain for
   `n7-assessment:{id}`, pinned to the first 32 characters of the hash.
5. On approval, the dossier payload is built from the stored assessment and submitted to the N0
   pipeline as `svc-n7`:
   - artifact `FIN-{project}-N6`;
   - purpose COMMERCIAL;
   - stage CONCEPT if synthetic, otherwise PROTOTYPE;
   - pinned `source_artifact_ids`.

   N0 recomputes the payload. On PASS, the reviewer records the RELEASE approval and the N0 handoff
   manifest to N6. The revision letter advances only when the payload changes.
6. Every N6 read re-verifies:
   - the manifest exists;
   - the stored payload bytes match their SHA-256;
   - the assessment is still live.

## 6. Security and privacy

- JWT on every endpoint except `/v1/n7/health` and `/mvp`.
- Tenant-scoped queries, so other tenants get 404.
- Customer references are pseudonymous (`customer_ref`). No PII is required.
- No secrets in N7. There are no bank, ERP or tax credentials because there are no such integrations.
- The dashboard inserts untrusted strings with `textContent` and never persists tokens.

## 7. Extension points (not implemented)

- Live bank balances or ERP actuals would enter as *evidence*, never as engine input without review.
  They would need:
  - a separate source with rights in N0;
  - a new `BANK_CONFIRMED` basis gated by an attestation flow;
  - a policy change in N0-FIN-001.
- Tax / GST, lender covenants and intraday liquidity are out of scope. Each would be its own
  rule-based module whose output is pinned into the assessment.
- LLM / SLM / ML: see `n7_llm_slm_dataset_guidance.md`. None of them would ever be an authority over
  figures or gating.
