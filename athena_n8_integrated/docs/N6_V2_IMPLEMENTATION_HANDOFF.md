# N6 v2 — Implementation Handoff

This is a handoff for the engineer who takes over **ATHENA N6 — Commercial Intelligence & Government
Tender Execution Engine**. It covers:

- where the code lives;
- how data flows;
- which interfaces must not break;
- the invariants the tests pin down;
- how to extend it safely.

For the user-facing summary, see [README_N6.md](../README_N6.md). For what changed, see
[N6_V2_RELEASE_NOTES.md](N6_V2_RELEASE_NOTES.md).

## 1. Scope and ownership

- **In place, integrated.** N6 v2 lives in `athena_n8_integrated/app/n6`, the N0–N8 MVP. It is not a
  standalone service.
- **Ownership moved.** Before v2, `app/n6` was vendored byte-identically from `athena_n7_integrated`.
  From v2 on, the N8 repository **owns** `app/n6`:
  - `tests/test_n0_sync.py` now checks only `app/n7` (and migration 0006) against the N7 repo;
  - `athena_n7_integrated/app/n6` stays at the v1 commercial review;
  - do not copy N7's `app/n6` over this one.
- **Shared N0.** The `COMMERCIAL_PROPOSAL` gate lives in `athena_n0_starter` and was synced to N1, N3,
  N4, N5, N7 and N8. Their suites were re-run after the sync. Change N0 only in `athena_n0_starter`,
  then copy it everywhere.
- **Synthetic only.** No tender, eligibility, approval or package may be real. See §6.

## 2. Code map

| File | Responsibility | Notes |
|---|---|---|
| `app/n6/tender_models.py` | Pydantic v2 contracts (`extra="forbid"`) → `schemas/n6/*.schema.json` | `data_origin: Literal["SYNTHETIC"]`; `portal_connection: Literal["NONE"]`; `synthetic: Literal[True]` on claims and documents |
| `app/n6/tender_engine.py` | Pure functions: `apply_amendment`, `cross_check`, `matrix`, `compliance_findings`, `commercial_risk`, `sensitivity`, `decide`, `revision_sha` | No I/O, clock or model; amounts via `app.rules` helpers (`contribution_margin_pct`, `minimum_selling_price`, `scale_pct`, `security_exposure`) |
| `app/n6/tender.py` | `TenderService` (`app.state.n6t`) + append-only tables | `n6_tender_revisions`, `n6_tender_evidence`, `n6_sensitivity_runs`, `n6_tender_reviews`, `n6_bid_packages`, `n6_tender_events` |
| `app/n6/commercial.py` | `CommercialService` (`app.state.n6c`) | `assess` embeds `n6t.evaluate(...)`, records `source_revisions`, seals `assessment_sha256`; `live_reasons` adds tender reasons; `_history` / `verify` added |
| `app/n6/router.py` | 12 paths / 14 operations | Role check in `run(...)`; fine-grained checks (clause owner, operator-only claims) inside the service |
| `app/main.py` | `commercial_approver` role (→ gateway_reviewer, release_manager); demo identities; `/mvp` → `app/static/index.html` | Imports `app.n6.tender` so the tables register |
| `migrations/versions/0008_n6_v2_tender_execution_tables.py` | Tables + frozen append-only trigger DDL | Postgres uses `n0_append_only()` from 0001 |
| `app/schema_export.py` | Writes `schemas/n6/<Name>.schema.json` and `schemas/openapi_combined_n0_n8_n6v2.json` | `--check` fails on drift |
| N0 `app/rules.py`, `app/models.py`, `app/pipeline.py` | `COMMERCIAL_PROPOSAL` type, `CommercialProposalPayload`, `N0-CPR-001..007`, `commercial_proposal_checks` | Routed to no node (`TYPE_DESTINATIONS["COMMERCIAL_PROPOSAL"] = []`) |

## 3. Data flow

```
N1 MARKET_BATCH / RFQ / BUYER_RECORD / COMMERCIAL_SHORTLIST (optional opportunity_ref, N0 PASS)
N2 PRD requirement (#REQ) · N3 BOM_RELEASE · N4 / N5 artifacts (clause upstream_ref / evidence refs, N0 PASS)
            │
POST /tender ──► TenderRevisionRecord r0  (source APPROVED + COMMERCIAL + SYNTHETIC; terms of this project)
POST /tender/amendments ──► r1, r2 …       (amendment_no = r+1, base = current hash, consistent)
POST /compliance-matrix ──► evidence rows (claims / documents by commercial_operator; checks by reviewer_owner)
            │
N7 LIVE reviewed FINANCE_DOSSIER (revised_cost, cash.min_balance, cash.minimum_cash_buffer, policy, target)
            │
POST /assess ──► N6CommercialAssessment { tender: {matrix_summary, commercial_risk, deadlines, findings,
                 recommendation}, source_revisions, assessment_sha256 }
POST /pricing-sensitivity ──► n6_sensitivity_runs (base_unchanged, run_sha256)   [never writes terms/assessment]
POST /review (commercial_approver) ──► EVIDENCE_ATTESTATION approval on n6-assessment:<id>
            └─ APPROVED + BID_CANDIDATE ──► N0 evaluate COMMERCIAL_PROPOSAL (svc-n6, CONCEPT, synthetic)
                     └─ PASS ──► RELEASE approval (no handoff) ──► n6_bid_packages LOCKED
GET /bid-package ──► latest LOCKED package, version n, recomputed integrity, LIVE / STALE
```

## 4. Interfaces that must not break

- **Used by N7:**
  - `state.n6c.terms(tenant, terms_id[, version])`
  - `state.n6c.consumption(tenant, project_id)`
  - `state.n6c.attach_finance(fin)`
  - `HandoffIntakeRequest` from `app.n6.service`
- `N6CommercialAssessment` only *gained* optional fields. Old rows validate, with `tender` and
  `assessment_sha256` set to `None`. A tender review of such a row is refused (409
  `ASSESSMENT_REQUIRED`), and `verify()` would also fail closed; reassess first.
- `GET /projects/{pid}/commercial` keeps `bid_release` starting with `NOT_AVAILABLE`, asserted by
  `tests/test_n7_e2e.py`. Its text now points at the nonbinding package.
- `TenderService.evaluate(...)` returns `None` when the project has no tender. Every pre-v2 path is
  therefore unchanged: the N7 suites and `smoke_n7` / `smoke_n8` run on it.

## 5. Invariants pinned by tests (`tests/test_n6_v2_controls.py`)

1. **Amendments.**
   - The sequence is gap-free.
   - The base hash must be the current revision, and the issue date lies before the due date and not
     before the previous amendment.
   - Deadlines only extend; there are no duplicate or missing clauses and documents.
   - Every cross-reference resolves (`TENDER_INCONSISTENT`) and upstream refs resolve.
   - The engine never mutates its input.
2. **Matrix.**
   - The latest claim wins, and a new claim clears the previous check.
   - A clause changed by an amendment after its claim becomes `STALE`, and can be neither verified
     nor claimed against the old hash.
   - Only the clause's `reviewer_owner` can verify, and never their own claim.
   - Eligibility claims need a declaration.
   - Evidence refs must resolve: an N0 PASS artifact in the tenant, or a PREPARED declared document.
3. **Decision.** BLOCK beats REWORK, which beats BID_CANDIDATE.
   - Deadline passed, margin below policy, exposure above headroom, a non-compliant mandatory clause
     or a revoked source mean NO_BID. A source revoked after assessment also makes that assessment
     `REASSESSMENT_REQUIRED`, and amendments are refused.
   - With no LIVE reviewed N7 dossier, the result is REWORK and sensitivity is refused.
4. **Sensitivity.** Exact Decimal results, computed from the locked base. The terms SHA and the
   assessment SHA are identical before and after (`base_unchanged: true`).
5. **Hash locks and review.** `assessment_sha256 == SHA-256(record − seal)`, and tampering is
   detected. Review refuses each of these:

   | Condition | Response |
   |---|---|
   | Hash mismatch | 409 `ASSESSMENT_HASH_MISMATCH` |
   | Superseded or stale assessment | 409 `STALE_REVIEW` |
   | Tender revision mismatch | 409 `TENDER_REVISION_STALE` |
   | Duplicate review | 409 `DUPLICATE_REVIEW` |
   | Reviewer is a preparer | 403 `SEPARATION_OF_DUTIES` |
   | Recommendation is not BID_CANDIDATE | 409 `NOT_A_BID_CANDIDATE` |
   | Reviewer lacks `commercial_approver` | 403 `ROLE_REQUIRED` |

6. **Package.**
   - The manifest hash equals the N0 payload hash.
   - N0 recomputes and routes it to no node, and the record is `binding: false` with
     `external_submission: NOT_PERFORMED`.
   - Approval records carry `synthetic: true`.
   - A later amendment marks the package STALE; a new review produces v2 at `@B`.
7. **Storage.** All six tables reject UPDATE and DELETE (triggers).

## 6. Strict scope — do not cross

- No GeM / CPPP / portal client, scraper, URL fetch or credential.
- No official eligibility verification, digital signature, contract, external bid submission,
  purchase authorisation or banking.

These are enforced in more than one layer:

- the contracts (Literal `SYNTHETIC` / `NONE` / `True`);
- the service (source `data_origin` must be SYNTHETIC);
- N0 (`N0-CPR-001` / `-002`, no route);
- the labels on every response.

A change that relaxes any of these needs an explicit product, legal and security decision, plus new
N0 rules. It is not an incremental feature.

## 7. Extending safely

- **New clause categories or document kinds.** Extend the `Literal`s in `tender_models.py`, then
  regenerate schemas (`python -m app.schema_export`).
- **New finding.** Add it to `tender_engine.RULES` with an outcome and stage, emit it from a pure
  function, and add an engine test. If it must also stop packaging, add an N0-CPR rule in
  `athena_n0_starter` and sync.
- **New manifest entry.** Append it in `TenderService._package`. The N0 contract only requires
  `entries` (min 1, `name` + 64-hex `sha256`), so no N0 change is needed.
- **Schema changes to tables.** Add migration `0009` with frozen DDL (never import app code in
  migrations), then run `alembic upgrade head && alembic check` on SQLite.
- **After any change:**
  - regenerate `docs/N6V2_FILE_SHA256_MANIFEST.json` (`python scripts/n6v2_file_manifest.py --write`);
  - run `python scripts/verify_release.py --write`;
  - run the full suite.

## 8. Verification commands

```bash
cd athena_n8_integrated
python -m pytest -q tests/test_n6_v2_controls.py        # N6 v2 controls (incl. both smoke scripts)
python -m pytest -q                                     # full N0–N8 regression
python scripts/smoke_n6_v2.py --with-n8 --json          # ₹4,750 / ₹10,000 synthetic tender + N8 smoke
python -m app.schema_export --check
python scripts/n6v2_file_manifest.py                    # docs/N6V2_FILE_SHA256_MANIFEST.json
python scripts/verify_release.py                        # RELEASE_MANIFEST.sha256
cd ../athena_n0_starter && python -m pytest -q tests/test_commercial_proposal_artifacts.py
```

## 9. Known limitations

- **One tender per project.** A second tender needs a new project id.
- **Single reviewer.** The internal review is a single approval. A multi-approver chain (for
  example, finance + legal) is not modelled.
- **Real clock for deadlines.** Deadline checks use the service clock (UTC). There are no holiday or
  business-day calendars.
- **New assessment stales the package.** Any new assessment, even with identical inputs, makes the
  previous package STALE, because the package is version-locked to one assessment.
- **No live PostgreSQL run.** PostgreSQL was not exercised live; the migration was checked on SQLite.
