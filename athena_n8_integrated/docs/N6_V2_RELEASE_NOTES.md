# N6 v2.0.0 — Release Notes

**ATHENA N6 — Commercial Intelligence & Government Tender Execution Engine.** It was upgraded in
place inside the integrated N0–N8 MVP (`athena_n8_integrated`); `N6_VERSION` goes from 0.2.0 to
2.0.0. The output is a **Nonbinding Commercial Proposal for internal review**:

- every tender, eligibility declaration, evidence item and approval is synthetic;
- nothing connects to GeM / CPPP or any portal;
- nothing is submitted, signed, purchased or banked.

## New

- **N6.1 Intake & amendments.**
  - `POST/GET /v1/n6/projects/{pid}/tender` and `POST …/tender/amendments`.
  - Intake needs a synthetic, approved, COMMERCIAL source and the project's own N6 terms, and
    upstream links (N1 opportunity, N2 PRD `#REQ`, N3–N5 artifacts) must be N0 PASS.
  - Revisions are hash-identified. Amendments are gap-free and bound to the current hash; they must
    be internally consistent, and deadlines can only be extended.
- **N6.2 Compliance matrix.** `GET/POST /v1/n6/projects/{pid}/compliance-matrix`.
  - Mandatory and preferred clauses carry their claimed evidence, `reviewer_owner` and linked
    document status.
  - Each clause lists its outstanding issues.
  - Owner-only verification, never of one's own claim.
  - A claim goes stale after an amendment changes its clause.
  - Eligibility claims need a synthetic declaration.
- **N6.3 Evidence completeness.** A required-document checklist with file hashes, evidence-reference
  resolution, the bid due date and an internal preparation buffer.
- **N6.4 Commercial & risk.** The margin is computed on the LIVE reviewed N7 dossier and checked
  against the N7 policy minimum and the price floor. Performance security + EMD exposure is compared
  with the simulated N7 cash headroom.
- **N6.5 Bid / no-bid & scenarios.**
  - `NO_BID` > `REWORK` > `BID_CANDIDATE_FOR_INTERNAL_REVIEW`.
  - `POST /v1/n6/projects/{pid}/pricing-sensitivity` covers discounts, cost inflation and extra
    security.
  - Scenarios never mutate the quotation (`base_unchanged: true`).
- **N6.6 Approval & packaging.**
  - `POST /v1/n6/projects/{pid}/review` takes a separate `commercial_approver`, the assessment hash
    and the tender-revision hash.
  - `GET /v1/n6/projects/{pid}/bid-package` returns a SHA-256-linked, version-locked manifest with
    integrity re-verification and LIVE / STALE status.
- **Hash locking.** `N6CommercialAssessment` gains:
  - `tender` (the full N6.1–N6.5 evaluation);
  - `bid_recommendation`;
  - `source_revisions` (terms, N7 dossier, tender revision, evidence head, matrix);
  - `assessment_sha256` (a seal re-verified at review).
- **N0.** New artifact type `COMMERCIAL_PROPOSAL` (`CommercialProposalPayload.v1`), routed to no node.
  - Rules `N0-CPR-001..007`: nonbinding, synthetic-only, recompute, cash exposure, mandatory
    evidence, state, pinned N7 basis.
  - New `COMMERCIAL` hard-policy category.
  - New helpers `scale_pct` and `security_exposure`.
  - Synced to every integrated repository.
- **Roles and demo keys.** New role `commercial_approver` (→ gateway_reviewer, release_manager).
  `N0_DEMO_API_KEY` adds `commercial_operator`; `N0_APPROVER_KEY` adds `commercial_approver`.
- **Schemas (`schemas/n6/`).**
  - New: `AmendmentEntry`, `PriceSensitivityRequest`, `PriceSensitivityScenario`, `TenderClause`.
  - `RequiredDocument` and `TenderIntake` did not exist before v2, so they were created rather than
    updated.
  - Also new: `N6EvidenceSubmission`, `N6TenderReview`, `N6TenderReviewRecord`, `N6TenderRevision`.
- **Dashboard.** `/mvp` has an N6 v2 section with:
  - tender / matrix load, claims and owner verification;
  - assessment tiles and pricing scenarios;
  - the independent review;
  - the bid-package view and JSON export.
- **Smoke.** `scripts/smoke_n6_v2.py` (`--with-n8` also runs `scripts/smoke_n8.py` on the same build):
  - ₹4,750.00 project cost and ₹10,000 sales value → 52.5000 % margin;
  - ₹700 security exposure against a ₹2,250 simulated headroom;
  - 2 / 2 mandatory clauses verified and 3 / 3 documents prepared;
  - 3 scenarios, all within policy;
  - the approver-key review locks a 14-entry nonbinding manifest.

## API

The API has 12 N6 paths and 14 operations. The brief's "12 total N6 paths" was read as distinct
paths: `/tender` and `/compliance-matrix` each carry a GET and a POST. All six existing endpoints are
kept unchanged.

## Changed / compatibility

| Change | Action for integrators |
|---|---|
| `app/n6` is owned by `athena_n8_integrated` (no longer vendored from `athena_n7_integrated`) | Do not re-copy N7's `app/n6` here; `tests/test_n0_sync.py` now checks only `app/n7` |
| Combined OpenAPI renamed `schemas/openapi_combined_n0_n8.json` → `schemas/openapi_combined_n0_n8_n6v2.json` | Update any tooling that reads the old file name |
| Dashboard file renamed `app/static/mvp.html` → `app/static/index.html` (route `/mvp` unchanged) | Update bookmarks to the file only; `app.main.MVP_HTML` points at the new file |
| Migration `0008_n6_v2_tender_execution_tables` (6 append-only tables with triggers) | `alembic upgrade head` (0001 … 0008) |
| `GET /v1/n6/projects/{pid}/commercial` adds `bid_recommendation`; `bid_release` text now names the nonbinding package (still starts with `NOT_AVAILABLE`) | None |
| `N6CommercialAssessment` gains 4 optional fields | Older records still validate; reassess before a tender review |
| Demo identities gain commercial roles | Tests / scripts relying on the demo key lacking N6 rights must be updated |

## Verification

- `tests/test_n6_v2_controls.py`: 20 tests, including both smoke scripts.
- `athena_n0_starter/tests/test_commercial_proposal_artifacts.py`: 18 tests.
- Full regression after the N0 sync:

  | Repository | Result |
  |---|---|
  | N0 | 278 passed |
  | N1 | 92 passed |
  | N3 | 177 passed, 1 skipped |
  | N4 | 226 passed |
  | N5 | 258 passed |
  | N7 | 266 passed |
  | N8 (N0–N8 incl. N6 v2) | 335 passed |

- `python -m app.schema_export --check` is clean.
- Migration 0008 was run on SQLite: upgrade, `alembic check` and downgrade.
- `/mvp` N6 section: driven in headless Chromium against a local server holding the smoke state
  (no console errors, no horizontal scroll at 390 px).
- File hashes: [N6V2_FILE_SHA256_MANIFEST.json](N6V2_FILE_SHA256_MANIFEST.json) (verify with
  `python scripts/n6v2_file_manifest.py`) and the repository's `RELEASE_MANIFEST.sha256`.

## Out of scope (by design)

- Real GeM / CPPP bidding.
- Live procurement-portal connections.
- Official tender-eligibility verification.
- Contract signature.
- External bid submission.
- Purchase authorisation.
- Banking.
