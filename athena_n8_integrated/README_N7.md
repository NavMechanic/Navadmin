# ATHENA N7 — Finance, Costing & Working-Capital Intelligence Engine

N7 turns the approved N5 BOM costing, N3 / N4 engineering and validation costs and the N6 customer
price and payment terms into an **N7 Financial Dossier** for N6 commercial review. It does this in six
stages:

| Stage | What it does |
|---|---|
| **N7.1 Cost data ingestion** | Re-derives the material baseline from the N5 selected quotations (BOM coverage, exact MPN, quote evidence hash, order quantity × price break + charges × FX). Ingests development / NRE, EMS / testing / freight, warranty and financing allowances and added costs as separately evidenced entries. |
| **N7.2 Cost engineering** | Baseline = material + development + manufacturing. Revised = baseline + additional + contingency. Computes the contribution margin and the price floor. |
| **N7.3 Working capital** | Builds dated receipts (N6 schedule) and payments (supplier / project schedule), reconciles every planned cost to its payments, and computes end-of-day balances on every movement date against the cash buffer. |
| **N7.4 Risk simulation** | Illustrative stress: material and non-material escalation, added costs and a customer payment delay, checked against the same buffer. |
| **N7.5 Guardrails** | Deterministic rules decide `BLOCK` > `REWORK` > `INTERNAL_FINANCE_DRAFT_READY`. |
| **N7.6 Approval & feedback** | An independent finance approver quotes the exact assessment hash. Approval submits a `FINANCE_DOSSIER` to N0, which recomputes every figure and releases it to **N6 only**. Feedback notes are recorded but never change an assessment. |

> **How this was built — please read.**
>
> - **No N0–N6 MVP existed in this workspace.** The brief describes an existing "ATHENA N0–N6 MVP
>   (Python, FastAPI, Pydantic, SQLite, browser dashboard)". None was found in the repository, its git
>   history, other branches or the connected Drive. N7 is therefore built on the integrated line
>   (`athena_n5_integrated` → this repository), with N0–N5 vendored byte-identically.
> - **N6 commercial review is new** (`app/n6/commercial.py`). Before this, N6 was only the minimal
>   receiver of N5 handoffs. It now has versioned customer terms and an internal margin / price-floor
>   assessment. It has **no bid, tender or quotation release**.
> - **The `/mvp` dashboard is new** (`app/static/mvp.html`; `app/static/index.html` in this N0–N8 repo).
> - **"Separate N0_APPROVER_KEY" is a separate signed identity.** This line already replaced static
>   demo keys with JWT (from N5), so the approver is a separately signed `finance_approver` JWT
>   identity, plus the exact assessment SHA-256. The approver must not be the analyst, the case
>   submitter or the N6 terms author.
> - **Funding is SIMULATED only.** Opening cash and the buffer are planning assumptions. A request
>   claiming bank confirmation is rejected (`BANK_VERIFICATION_CLAIMED`).
> - **Not included:**
>   - no bank / ERP API, accounting, tax / GST determination, intraday liquidity, lender covenant
>     check, tender submission or binding commitment;
>   - no LLM, SLM or ML model at runtime (see `docs/n7_llm_slm_dataset_guidance.md`).

## Layout

```
app/n7/models.py      N7 contracts (6 required JSON schemas + record schemas), Decimal everywhere
app/n7/engine.py      pure Decimal engine for N7.1 – N7.5 (no I/O, no clock, no model)
app/n7/finance.py     FinanceService: analyze, assessment, preview, review → N0 release, report, handoff, feedback
app/n7/db.py          append-only tables n7_cases / n7_assessments / n7_reviews / n7_dossiers / n7_feedback / n7_finance_events
app/n7/router.py      /v1/n7 API (8 finance endpoints + the earlier intake endpoints)
app/n7/service.py     earlier intake of N5 handoffs as draft material cost records (kept)
app/n6/commercial.py  N6 terms (versioned), commercial assessment, REASSESSMENT_REQUIRED live status
app/static/index.html /mvp dashboard (mvp.html in athena_n7_integrated) (cash-flow chart, stress, review, JSON export); no external assets
app/rules.py          (N0) shared finance helpers + FINANCE_DOSSIER policy N0-FIN-001..011
migrations/versions/0006_n6_commercial_n7_finance_tables.py
scripts/smoke_n7.py   synthetic end-to-end smoke run (SIMULATED funding, CONCEPT stage)
```

## Contracts

| Input | Output |
|---|---|
| N5 selected quotations (released `SOURCING_HANDOFF` to N7, hash-verified, live) | material baseline, re-derived line by line |
| NRE / engineering / validation entries (`N7IncrementalCost`, N3 / N4 evidence) | development allocation (total and per unit) |
| Manufacturing & testing (`N7ManufacturingCost`: unit × qty = total) | project cost breakdown |
| Warranty and financing allowances, added costs (separate entries) | revised cost and contribution |
| N6 customer payment schedule (`/v1/n6/terms`, versioned) | receivable events |
| Supplier / project payment schedule (every cost reconciled) | payable events |
| Simulated funding (opening cash, minimum buffer, as-of date) | working-capital assessment (daily balances, minimum, gap) |
| Stress assumptions (`N7StressAssumptions`) | sensitivity report (stressed minimum balance, cost and margin) |
| Reviewer approval (exact assessment hash + separate `finance_approver` identity) | controlled `FINANCE_DOSSIER` released to N6 |

The six required schemas are in `schemas/`:

- `n7_cash_movement`
- `n7_finance_case`
- `n7_finance_review`
- `n7_incremental_cost`
- `n7_feedback`
- `n7_stress_assumptions`

Record schemas sit alongside them:

- `n7_assessment`, `n7_review`, `n7_dossier`, `n7_feedback_record`, `n7_manufacturing_cost`
- `n6_commercial_*`, `n6_terms_record`
- N0 `payloads/FinanceDossierPayload.v1`

The combined spec is `schemas/N0_N1_N2_N3_N4_N5_N6_N7_OpenAPI.json`.

## Decimal math

All amounts are `Decimal`, serialised as strings. Sums are exact. Only divisions are quantised:

- money to cents, `ROUND_HALF_UP`;
- percentages to 4 decimals;
- P_min rounds **up**, so the floor never undercuts the target margin.

```
Revised Cost           = Baseline + Additional + Contingency          Contingency = rate × (Baseline + Additional)
Contribution Margin %  = (Revenue − Revised Cost) / Revenue × 100
P_min                  = Project (revised) Cost / (1 − Target Margin)  (and per unit: ÷ quantity)
Cash                   end-of-day balance on every receipt / payment date (same-day netting); the opening
                       balance on the as-of date counts; minimum checked against the buffer
Stress (illustrative)  MATERIAL payments × (1 + m %), other payments × (1 + n %), receipts + d days,
                       added costs appended once
```

Worked reference case (tests, smoke script): the N5 material is ₹244.00 for 10 units.

| Item | Amount |
|---|---|
| Development | 1500 |
| Manufacturing | 1150 |
| **Baseline** | **2894.00** |
| Additional (warranty 100 + financing 60 + programme management 100) | 260 |
| Contingency (5 %) | 157.70 |
| **Revised cost** | **3311.70** |
| Revenue (₹500 × 10) | 5000 |
| **Contribution margin** | **33.7660 %** |
| **P_min** (25 % target) | **4415.60 project, 441.56 per unit** |

Simulated cash: opening 2500 and buffer 500 give a minimum of 1006.00 on 2027-03-05. The stress case
(+10 % material, +5 % other, receipts 30 days late, ₹120 expedite) gives a minimum of 556.10.

## Guardrails

| Condition | Result | Code |
|---|---|---|
| Funding claims bank confirmation / `bank_verified: true` | **rejected** (422) | `BANK_VERIFICATION_CLAIMED` |
| Duplicate case (same case ref / identical content) | **rejected** (409) | `DUPLICATE_CASE` |
| Duplicate review of an assessment | **rejected** (409) | `DUPLICATE_REVIEW` |
| Review of a superseded assessment, or after a BOM / costing / rights / terms change | **rejected** (409) | `STALE_REVIEW` |
| Material baseline does not re-derive from the N5 quotations / BOM line unquoted / MPN differs | BLOCK | `MATERIAL_BASELINE_INVALID` |
| Scheduled receipts exceed revenue | BLOCK | `RECEIPTS_EXCEED_REVENUE` |
| Cash below the buffer (unfunded) | BLOCK | `CASH_BUFFER_BREACH` |
| Margin below policy (default 15 %) | BLOCK | `MARGIN_BELOW_POLICY` |
| A planned cost not fully in the payment schedule | REWORK | `COSTS_NOT_IN_CASH_SCHEDULE` |
| Payments exceed a planned cost | REWORK | `CASH_SCHEDULE_EXCEEDS_COST` |
| Stress scenario breaches the buffer | REWORK | `STRESS_BUFFER_BREACH` |
| N6 quantity ≠ N5 build quantity; manufacturing total ≠ unit × qty; movement before as-of | REWORK | `QUANTITY_MISMATCH`, `MANUFACTURING_TOTAL_MISMATCH`, `MOVEMENT_BEFORE_OPENING` |
| Cited N0 evidence does not resolve to PASS (or hash differs) | REWORK | `EVIDENCE_UNRESOLVED` |
| N7 costs change after an N6 assessment | N6 → `REASSESSMENT_REQUIRED` | controlled reassessment via `/v1/n6/projects/{pid}/assess` |

Malformed cases are also rejected with 422, under these codes:

- `UNKNOWN_COST_REF`
- `PAYMENT_DIRECTION`
- `CATEGORY_MISMATCH`
- `DUPLICATE_COST_ID`
- `DUPLICATE_MOVEMENT_ID`
- `CURRENCY_MISMATCH` (N7 does no FX; FX belongs to N5)
- `TERMS_SUPERSEDED`
- `PROJECT_MISMATCH` / `PRD_MISMATCH`

Some findings are INFO only and never change the state:

- missing warranty / financing allowance
- partially scheduled receipts
- stressed margin below policy
- `SIMULATED_FUNDING`
- `SYNTHETIC_DRAFT`

**N0 finance gateway (`FINANCE_DOSSIER`, rules N0-FIN-001..011).** N0 recomputes the dossier with the
same helpers and BLOCKs on any of these:

- bank-verification claims
- binding or non-N6 targets
- missing labels
- a state other than READY
- approver / preparer overlap
- recompute mismatch, margin, buffer, stress, receipts or schedule
- an unpinned N5 input

Explicitly synthetic dossiers pass at CONCEPT stage only. A FINANCE_DOSSIER can only be routed to N6
(`DESTINATION_NOT_ALLOWED` otherwise), so real procurement and bid-release gates stay closed.

## API

| Method | Path | Role | |
|---|---|---|---|
| POST | `/v1/n7/projects/{pid}/analyze` | finance_analyst | N7.1–N7.5 → assessment |
| GET | `/v1/n7/projects/{pid}/assessment` | readers | latest assessment, CURRENT / STALE + reasons, review |
| GET | `/v1/n7/projects/{pid}/preview` | readers | unreleased dossier draft, blockers, who may review |
| POST | `/v1/n7/projects/{pid}/review` | finance_approver | `{assessment_sha256, decision, reason}` → N0 release on approval |
| GET | `/v1/n7/projects/{pid}/report` | readers | N7 Financial Dossier report (JSON export, audit trail) |
| GET | `/v1/n7/projects/{pid}/handoff` | readers | versioned nonbinding handoff: current dossier (LIVE / STALE), history, N6 status |
| POST | `/v1/n7/projects/{pid}/feedback` | finance_analyst / finance_approver | correction notes (`applied: false`) |
| GET | `/v1/n7/health` | public | version, policy, "no integrations" |
| POST | `/v1/n6/terms` · GET `/v1/n6/terms/{id}` | commercial_operator / readers | customer price + receipts (versioned) |
| POST | `/v1/n6/projects/{pid}/assess` · GET `/v1/n6/projects/{pid}/commercial` | commercial_operator / readers | margin and P_min on the best cost basis |

Roles (JWT, implied N0 capabilities):

- `finance_analyst` → producer
- `finance_approver` → gateway_reviewer, release_manager
- `commercial_operator` (terms, N6 assessment)
- readers also include `auditor`

## N6 integration

N6 assessments choose the best available cost basis:

1. **`N7_REVIEWED_DOSSIER`**, the LIVE N0-released N7 dossier. N6 uses N7's adjusted project cost
   for margin and P_min. Only this basis can be `COMMERCIAL_REVIEW_READY` (or `PRICE_BELOW_FLOOR`).
2. **`N7_REVIEW_PENDING`**, an N7 assessment without a live reviewed dossier.
3. **`N5_BASIC_SNAPSHOT`**, the material-only indicative quote. This status is `INDICATIVE_ONLY`.
4. **`NO_COST_BASIS`**.

N6 reads `REASSESSMENT_REQUIRED` in any of these cases:

- a new N7 assessment or dossier is created;
- the dossier turns STALE (N5 handoff blocked by a BOM / PRD revision or a rights revocation);
- the terms are revised.

N6 then needs a controlled reassessment, which creates a new N6 record superseding the old one.

## Running it

```bash
cd athena_n7_integrated && pip install -r requirements.txt
python -m pytest -q                       # full N0–N7 suite
python scripts/smoke_n7.py                # synthetic N0→N5→N6→N7→N6 run, SIMULATED funding
uvicorn app.main:app                      # then open http://127.0.0.1:8000/mvp (paste reader + approver JWTs)
python -m app.schema_export --check       # schemas / OpenAPI drift check
N0_DATABASE_URL=sqlite:///./var/athena.db alembic upgrade head   # 0001 … 0006
```

`N7_MIN_CONTRIBUTION_MARGIN_PCT` (default 15) and `N7_DEFAULT_TARGET_MARGIN` (default 0.25) set the
policy.

## Tests

| File | Covers |
|---|---|
| `tests/test_n7_engine.py` | reference math, daily cash and minimum, stress, every BLOCK / REWORK rule, INFO flags, state precedence, determinism |
| `tests/test_n7_api.py` | the eight endpoints, roles, authentication, tenant isolation, validation, feedback never alters an assessment |
| `tests/test_n7_guardrails.py` | bank claims, duplicates, malformed schedules, receipts > revenue, margin, buffer, stress, evidence, superseded terms, wrong handoff target, project / PRD mismatch |
| `tests/test_n7_approval.py` | release to N6 only via N0, separation of duties (analyst, terms author), exact hash, BLOCK / REWORK not approvable, duplicate review, rejection, synthetic CONCEPT drafts |
| `tests/test_n7_n6_integration.py` | controlled reassessment after cost changes, stale reviews (superseded, BOM revision), rights revocation, terms revision, price floor, cost-basis ladder, no bid release, no routing beyond N6 |
| `tests/test_n7_persistence.py` | append-only triggers, hash seal, restart, Alembic 0006 upgrade / check / downgrade |
| `tests/test_n7_schemas.py` | the six schemas, record schemas, drift check, combined OpenAPI |
| `tests/test_n7_dashboard.py` | `/mvp` served, self-contained, no `innerHTML` / token persistence |
| `tests/test_n7_e2e.py` | N0 → N2 → N3 → N5 → N6 → N7 → N0 → N6 chain; smoke script |
| `tests/test_n0_sync.py` | vendored N0 / N1 / N2–N3 / N4–N8 / N5 are byte-identical to their source repositories |

## Not verified here

- PostgreSQL was not run live. Migration 0006 was exercised on SQLite (upgrade, `alembic check`,
  downgrade).
- The `/mvp` dashboard was rendered in headless Chromium against captured API responses (light, dark,
  390 px). The end-to-end API flow it calls is covered by the tests.
- Only JWT HS256 tokens minted in tests were used. There were no real identity-provider keys.
