# ATHENA N6 — Commercial Intelligence & Government Tender Execution Engine (v2)

N6 v2 upgrades the existing N6 commercial review **in place**, inside this integrated N0–N8 MVP
(`app/n6`). It is not a standalone app. It turns a **synthetic** government-style tender into an
internally reviewed, **nonbinding** commercial proposal. It works from:

- the N1 opportunity;
- the N2 PRD requirements;
- the N3–N5 engineering, verification and sourcing artifacts;
- the N7 adjusted project cost and simulated working capital.

Everything before v2 still works unchanged: N5 handoff intake, versioned customer terms, the
cost-basis ladder, and REASSESSMENT_REQUIRED when N7 costs move. N7 still reads `state.n6c`.

| Stage | What it does |
|---|---|
| **N6.1 Intake & amendments** | Takes in a synthetic tender. Its N0 source must be APPROVED, permit COMMERCIAL and have `data_origin: SYNTHETIC`; `portal_connection` can only be `NONE`. The tender is priced on existing N6 terms. Clause `upstream_ref`s (an N2 PRD requirement `ID@REV#REQ`, or any N3–N5 artifact) and the optional N1 opportunity must be N0 PASS artifacts. Amendments are numbered, gap-free corrigenda bound to the exact current revision SHA-256. Deadlines can only be extended. Clauses and documents cannot be duplicated or left missing, and every clause ↔ document cross-reference must resolve. |
| **N6.2 Compliance matrix** | Builds a clause-by-clause matrix (MANDATORY / PREFERRED; ELIGIBILITY, TECHNICAL, COMMERCIAL, LEGAL, DELIVERY). For each clause it tracks: the latest claim and its evidence; the clause's `reviewer_owner`, who verifies it and never their own claim; linked document status; and outstanding issues. A claim becomes STALE when an amendment changes its clause, and a new claim clears the old verification. Eligibility claims need a synthetic declaration. |
| **N6.3 Evidence completeness** | Checks the required-document checklist (PREPARED needs a file SHA-256). Evidence references (`ID@REV` N0 PASS artifact or `DOC:<doc_id>` PREPARED) must resolve. Deadline checks: `BID_DEADLINE_PASSED` (BLOCK) and `PREPARATION_DEADLINE_AT_RISK` inside the internal `prep_buffer_days` (REWORK). |
| **N6.4 Commercial & risk** | Computes the contribution margin on the LIVE reviewed N7 dossier's adjusted project cost against N7's policy minimum, and the price floor at the target margin. Performance security + EMD exposure is compared with the simulated N7 cash headroom (minimum balance − buffer). Uses the shared N0 Decimal helpers. |
| **N6.5 Bid / no-bid & scenarios** | Decides `NO_BID` > `REWORK` > `BID_CANDIDATE_FOR_INTERNAL_REVIEW`. Pricing-sensitivity scenarios (price discount, cost increase, extra security) are computed on the locked base. The quotation, terms and assessment are never modified, and the run reports `base_unchanged`. |
| **N6.6 Approval & packaging** | An independent `commercial_approver` quotes the assessment SHA-256 and the tender-revision SHA-256. Approval submits a `COMMERCIAL_PROPOSAL` to N0, which recomputes it, routes it to **no node**, and locks a SHA-256-linked, version-locked internal bid-package manifest. |

> **Boundaries — please read.**
>
> - **Synthetic only.** Every tender, eligibility declaration, clause claim, document status and
>   approval is explicitly labelled synthetic:
>   - `data_origin: SYNTHETIC` and `synthetic: true` in the contracts;
>   - `approvals_synthetic: true` on reviews;
>   - the `SYNTHETIC TENDER` label on every view and package;
>   - N0 `N0-CPR-002`.
>
>   A source whose `data_origin` is REAL or MIXED is refused (409 `TENDER_SOURCE_INVALID`).
> - **No portals.** There is no GeM / CPPP or other procurement-portal connection, client or URL
>   fetch. `portal_reference` is a free-text label that is never dereferenced, and
>   `portal_connection` only admits `NONE`.
> - **No official eligibility verification.** Clause "verification" means an internal owner check
>   of synthetic evidence. It is not an official eligibility determination.
> - **No bid, contract, purchase or banking.** The output is a **Nonbinding Commercial Proposal for
>   internal review**:
>   - `binding: false`, `external_submission: NOT_PERFORMED`, enforced by N0 `N0-CPR-001`;
>   - `COMMERCIAL_PROPOSAL` has no route to any node;
>   - there is no submit / sign / purchase endpoint;
>   - cash and security figures come from N7's **simulated** funding, never a bank.
> - **Separate demo authorization.** Two static keys sit on top of JWT:
>   - `N0_DEMO_API_KEY` is `lifecycle_analyst` + `commercial_operator`. It prepares terms, tenders,
>     claims and documents, assesses and runs scenarios, but **cannot review**.
>   - `N0_APPROVER_KEY` is `lifecycle_reviewer` + `commercial_approver`. It verifies the clauses it
>     owns and reviews, but **cannot record terms, claim evidence or assess**.
>   - The reviewer must not be a preparer (terms, tender / amendment, claim / document or assessment
>     author).

## Layout

```
app/n6/tender_models.py   N6 v2 contracts → schemas/n6/<Name>.schema.json (TenderIntake, TenderClause,
                          RequiredDocument, AmendmentEntry, PriceSensitivityRequest, PriceSensitivityScenario,
                          N6EvidenceSubmission, N6TenderReview, N6TenderReviewRecord, N6TenderRevision)
app/n6/tender_engine.py   pure engine N6.1–N6.5 (no I/O, clock or model): amendments, matrix, findings,
                          commercial risk, sensitivity
app/n6/tender.py          TenderService + 6 append-only tables (migration 0008): intake, amendments,
                          evidence, evaluation, sensitivity, review → N0 COMMERCIAL_PROPOSAL, bid package
app/n6/commercial.py      terms + assessment (now with the tender block, source_revisions, assessment_sha256)
app/n6/service.py         N5 SOURCING_HANDOFF intake (unchanged)
app/n6/router.py          the 12 /v1/n6 paths (14 operations)
app/rules.py (N0)         COMMERCIAL_PROPOSAL policy N0-CPR-001..007, scale_pct / security_exposure
app/static/index.html     /mvp dashboard (formerly mvp.html) with the N6 v2 section
scripts/smoke_n6_v2.py    ₹4,750 cost / ₹10,000 sales synthetic tender end to end (+ --with-n8)
```

## Contracts

| Schema (`schemas/n6/`) | Purpose |
|---|---|
| `TenderIntake` | Tender id, title, pseudonymous buyer, `data_origin: SYNTHETIC`, source (`source_id`, `document_sha256`, `portal_connection: NONE`), optional N1 `opportunity_ref`, `terms_id`, quantity, currency, `bid_due_at`, `prep_buffer_days`, `performance_security_pct`, `emd_amount`, clauses, required documents (unique ids). |
| `TenderClause` | `clause_id`, category, MANDATORY / PREFERRED, text, `reviewer_owner` principal, `evidence_required` doc ids, `upstream_ref`. |
| `RequiredDocument` | `doc_id`, title, kind (EMD / performance-security declaration, technical compliance sheet, price schedule, experience, turnover, OEM authorization, test report, other), mandatory, linked clauses. |
| `AmendmentEntry` | `amendment_no`, `base_revision_sha256`, `issued_at`, summary, `source_document_sha256`, changes (ADD / MODIFY / REMOVE_CLAUSE, ADD / REMOVE_DOCUMENT, EXTEND_DEADLINE, CHANGE_SECURITY). |
| `N6EvidenceSubmission` | `tender_revision_sha256` hash lock, synthetic clause claims, owner checks, document status updates. |
| `PriceSensitivityRequest` / `PriceSensitivityScenario` | Optional `assessment_sha256` lock; 1–10 scenarios with `price_discount_pct` (0–90), `cost_increase_pct` (0–200) and `additional_security_pct` (0–50 pp). |
| `N6TenderReview` / `N6TenderReviewRecord` | `assessment_sha256`, `tender_revision_sha256`, decision, reason; the record adds the reviewer, the approval event and the package summary. |
| `N6TenderRevision` | The stored, hash-identified tender revision (intake, `clause_changed_in`, amendments). |

`N6CommercialAssessment` (`schemas/n6_commercial_assessment.schema.json`) gains four optional
fields: `tender`, `bid_recommendation`, `source_revisions` and `assessment_sha256`. Pre-v2 records
still validate. The N0 payload contract is `schemas/payloads/CommercialProposalPayload.v1.schema.json`.
The combined spec is `schemas/openapi_combined_n0_n8_n6v2.json`.

## Hash locking

- **Tender revisions.** Each revision hashes `{tender_id, revision, intake, clause_changed_in,
  amendments}`. Each amendment and every evidence submission must quote the current hash (409
  `AMENDMENT_BASE_MISMATCH` / `TENDER_REVISION_STALE`).
- **Assessment.** `assessment_sha256` is the SHA-256 of the canonical record without itself.
  `source_revisions` pins:
  - the terms ref and SHA;
  - the N7 dossier artifact, payload SHA and N7 assessment SHA;
  - the tender revision SHA, the evidence head and the compliance-matrix SHA.

  The review re-verifies the seal (409 `ASSESSMENT_INTEGRITY`).
- **Staleness.** An amendment, new evidence, a passed due date, a revoked tender source, revised terms
  or an N7 cost change makes the assessment `REASSESSMENT_REQUIRED`. A review of it is refused (`STALE_REVIEW` /
  `TENDER_REVISION_STALE`).
- **Bid package.** The manifest lists SHA-256 entries for:
  - the tender revision, the tender source document and each amendment document;
  - the assessment, the terms and the N7 cost-basis payload;
  - the compliance matrix and the approval event;
  - the technical references (PRD, BOM, N1 opportunity payload SHAs);
  - each prepared document file;
  - the latest sensitivity run.

  The manifest hash equals the N0 artifact `payload_sha256`. `GET /bid-package` recomputes both. A
  new review creates a new N0 revision (`N6P-<project>@A`, `@B`, …) and a new package `version`.
  Older packages read `STALE` once anything they were locked to changes.

## Guardrails (`app/n6/tender_engine.py`)

| Condition | Result |
|---|---|
| Tender source no longer APPROVED; mandatory clause DOES_NOT_COMPLY; bid due date passed; margin below N7 policy; security + EMD > simulated cash headroom | BLOCK → `NO_BID` |
| Mandatory clause unclaimed / partial / unverified / stale after amendment; eligibility without synthetic declaration; unresolved evidence; mandatory document not prepared; inside the preparation buffer; no LIVE reviewed N7 dossier (or it priced other terms); terms quantity ≠ tender quantity; unit price below the N7 floor | REWORK |
| Preferred clause gap; synthetic tender; no external submission | INFO |

**N0 gate** (`athena_n0_starter`, synced to every integrated repo): `COMMERCIAL_PROPOSAL` rules
`N0-CPR-001..007` BLOCK:

- a binding or submitted proposal;
- non-synthetic tender evidence;
- recompute mismatches in revenue, margin, security exposure or cash headroom;
- a cash-exposure breach;
- open mandatory evidence;
- a non-candidate state;
- an unpinned or unresolvable N7 cost basis.

It also applies the existing separation-of-duties rule and `MARGIN_BELOW_POLICY`.

## API — 12 paths (14 operations) under `/v1/n6`

| Method | Path | Role |
|---|---|---|
| POST | `/intake` | commercial_operator (N5 SOURCING_HANDOFF → draft bid input) |
| GET | `/bid-inputs/{intake_id}` | readers |
| POST | `/terms` | commercial_operator |
| GET | `/terms/{terms_id}` | readers |
| POST | `/projects/{pid}/assess` | commercial_operator (adds N6.1–N6.5 when the project has a tender) |
| GET | `/projects/{pid}/commercial` | readers |
| POST / GET | `/projects/{pid}/tender` | commercial_operator / readers |
| POST | `/projects/{pid}/tender/amendments` | commercial_operator |
| GET / POST | `/projects/{pid}/compliance-matrix` | readers / commercial_operator (claims, documents) or the clause `reviewer_owner` (checks) |
| POST | `/projects/{pid}/pricing-sensitivity` | commercial_operator or commercial_approver |
| POST | `/projects/{pid}/review` | commercial_approver |
| GET | `/projects/{pid}/bid-package` | readers |

Readers are `commercial_operator`, `commercial_approver`, `procurement_approver`, `finance_analyst`,
`finance_approver` and `auditor`. The new `commercial_approver` role implies `gateway_reviewer` and
`release_manager`.

## Running it

```bash
cd athena_n8_integrated && pip install -r requirements.txt
python -m pytest -q                               # full N0–N8 suite incl. tests/test_n6_v2_controls.py
python scripts/smoke_n6_v2.py --with-n8           # synthetic tender, then the N8 smoke on the same build
N0_DEMO_API_KEY=… N0_APPROVER_KEY=… uvicorn app.main:app      # http://127.0.0.1:8000/mvp (N6 v2 section)
python -m app.schema_export --check               # schemas/n6 + openapi_combined_n0_n8_n6v2.json
python scripts/n6v2_file_manifest.py              # docs/N6V2_FILE_SHA256_MANIFEST.json
N0_DATABASE_URL=sqlite:///./var/athena.db alembic upgrade head   # 0001 … 0008
```

The smoke run (fabricated figures) works through these numbers:

- **N7 adjusted project cost ₹4,750.00:**
  - material 244;
  - NRE 1,500 + validation 500;
  - EMS 100 × 10 + test 30 × 10 + freight 200;
  - warranty 300 + financing 200;
  - PM 506;
  - contingency 0.
- **Sales:** 10 × ₹1,000 = ₹10,000 → margin 52.5000 % (policy ≥ 15 %), floor ₹633.34 / unit at a
  25 % target.
- **Security:** 5 % + EMD ₹200 = ₹700 against a simulated headroom of ₹2,250 (minimum ₹2,750 −
  buffer ₹500).
- **Evidence:** 2 mandatory clauses claimed by demo-operator and verified by demo-approver; 3
  documents prepared.
- **Scenarios:** 10 % discount → 47.2222 %; 15 % cost increase → 45.3750 %; +10 pp security →
  ₹1,700 exposure, within headroom.
- **Review:** the review by the approver key locks `N6P-<project>@A`, a 14-entry nonbinding
  manifest.

## Tests

`tests/test_n6_v2_controls.py` covers:

- the pure engine:
  - amendment sequencing, base hash and consistency;
  - deadlines and decision precedence;
  - margin / floor / exposure;
  - exact sensitivity that never touches the base;
- tender intake: synthetic source, consistency, upstream PRD / BOM / N1 links, roles;
- amendment consistency and revision history;
- the compliance matrix: hash lock, owner-only verification, no self-verification, staleness after
  amendment, re-claim / re-check;
- bid and preparation deadlines;
- a revoked tender source (REASSESSMENT_REQUIRED, then NO_BID, amendments refused);
- no-cost-basis REWORK;
- the N7-integrated commercial risk and a NO_BID on cash exposure;
- non-mutating pricing sensitivity;
- assessment / source hash locking and tamper detection;
- independent review and separation of duties;
- the SHA-256-linked, version-locked bid-package export, including the STALE → v2 lifecycle;
- append-only tables, the demo / approver key split, the 12 paths and v2 schemas, the dashboard,
  and `smoke_n6_v2.py --with-n8`.

N0's `tests/test_commercial_proposal_artifacts.py` covers the `COMMERCIAL_PROPOSAL` gate.

## Not verified here

- No real tender, portal, bidder registration or eligibility certificate was used or contacted.
- PostgreSQL was not run live. Migration 0008 was exercised on SQLite (upgrade, `alembic check`,
  downgrade).
- The `/mvp` N6 section was driven in headless Chromium against a local server holding the smoke-run
  state.
