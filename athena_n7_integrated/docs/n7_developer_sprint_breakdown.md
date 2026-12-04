# N7 developer sprint breakdown

Two-week sprints, one backend pair plus a part-time front-end and QA owner. Each sprint ends green on
the full N0–N7 suite. Sprints 1–4 are **delivered in this repository**; 5–6 are proposed follow-ups.

## Sprint 1 — contracts and shared math (delivered)

| Story | Acceptance |
|---|---|
| N0 finance helpers in `app.rules` (contingency, revised cost, margin, P_min, daily cash, minimum balance, stress) | exact Decimal; P_min rounds up; unit tests in `athena_n0_starter/tests/test_finance_artifacts.py` |
| `FINANCE_DOSSIER` artifact type, payload model, N0-FIN-001..011, routing to N6 only | N0 recomputes every figure; synthetic drafts at CONCEPT only |
| N7 Pydantic contracts and the six JSON schemas | `schemas/n7_*.schema.json`, drift check |

## Sprint 2 — engine and persistence (delivered)

| Story | Acceptance |
|---|---|
| `engine.py` N7.1–N7.5 | reference case 3311.70 / 33.7660 % / 441.56; every guardrail parametrized |
| append-only tables + migration 0006 with frozen trigger DDL | UPDATE / DELETE refused; `alembic check` clean |
| analyze endpoint with input pinning (N5 handoff verification, terms version, evidence resolution) | rejections for bank claims, duplicates, malformed schedules |

## Sprint 3 — review, release and N6 (delivered)

| Story | Acceptance |
|---|---|
| review with exact hash, separate `finance_approver`, SoD (analyst, submitter, terms author) | 403 / 409 codes covered |
| N0 submission and N6-only release; versioned handoff view | `FIN-{pid}-N6@A`, `@B` …; manifest re-verified on read |
| stale detection (superseded, N5 block, BOM revision, terms revision) | `STALE_REVIEW`; dossier `STALE` |
| N6 terms + commercial assessment + `REASSESSMENT_REQUIRED` | cost-basis ladder; price floor; no bid release |

## Sprint 4 — dashboard, smoke, docs (delivered)

| Story | Acceptance |
|---|---|
| `/mvp` dashboard: tiles, cash chart (base vs stress vs buffer, crosshair tooltip, table view), review, JSON export | self-contained; light / dark; phone width; palette validated for CVD |
| `scripts/smoke_n7.py` | synthetic, SIMULATED, CONCEPT dossier released, N6 ready |
| README_N7, blueprint, this plan, LLM / SLM / dataset guidance | reviewed with the scope boundaries |

## Sprint 5 — hardening (proposed)

- PostgreSQL CI job running migrations 0001–0006 and the suite against a live server.
- RS256 / JWKS identity-provider integration test for the finance approver.
- Quote-validity guardrail: REWORK when an N5 quote expires before its scheduled payment date.
- Multi-currency cases, if N5 handoffs ever carry several base currencies (N7 itself stays FX-free).
- Report export to PDF for reviewers (render from the JSON report; never recompute).

## Sprint 6 — optional assistive AI (proposed, behind flags)

- Offline dataset curation from feedback records (see the guidance document).
- An SLM extractor that proposes `N7IncrementalCost` entries from quotations / invoices **as drafts**
  that an analyst must confirm; the engine still computes everything.
- LLM narrative for the dossier, generated from the stored assessment only, labelled, never used as
  evidence and never shown without the figures.

## Definition of done (every story)

- Decimal only; no float in figures. Every new rule has a code, an outcome and a test.
- Append-only persistence; any new table gets a migration with frozen trigger DDL.
- No outbound network calls without an N0 source, rights and an explicit configuration flag.
- `python -m app.schema_export --check` and the full suite pass; vendored N0–N5 stay byte-identical.
