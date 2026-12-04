# ATHENA N0–N7 (integrated) — with N7 Finance, Costing & Working-Capital Intelligence

This repository mounts every ATHENA node built so far on the N0 data-quality gateway. They share one
database, object store, audit / approval chain and authenticator.

| Node | Package | Origin |
|---|---|---|
| N0 gateway | `app/gateway.py`, `app/*.py` | byte-identical to `athena_n0_starter` (now with `FINANCE_DOSSIER`, N0-FIN-001..011) |
| N1 market intelligence | `app/n1` | byte-identical to `athena_n1_integrated` |
| N2 PRD, N3 design | `app/n2`, `app/n3` | byte-identical to `athena_n3_integrated` |
| N4 verification, N8 receiver | `app/n4`, `app/n8` | byte-identical to `athena_n4_integrated` |
| N5 procurement | `app/n5` | byte-identical to `athena_n5_integrated` |
| **N6 commercial review** | `app/n6` | **owned here.** The N5 bid-input receiver plus versioned customer terms and a nonbinding margin / price-floor review |
| **N7 finance** | `app/n7` | **owned here.** See **[README_N7.md](README_N7.md)** |
| `/mvp` dashboard | `app/static/mvp.html` | **new here** |

`tests/test_n0_sync.py` fails as soon as a vendored copy drifts from its source repository.

> **Scope note.** The N7 brief refers to an existing "N0–N6 MVP with a browser dashboard". No such MVP
> exists in this workspace (repository, history, branches or Drive), so N7, the N6 commercial review
> and the `/mvp` dashboard were built on this integrated line. Funding is simulated only. There is no
> bank, ERP, tax / GST or lender integration, and nothing produced is binding.

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q                 # full N0–N7 suite
python scripts/smoke_n7.py          # synthetic end-to-end: ₹3311.70 revised cost, 33.7660 % margin, SIMULATED cash
uvicorn app.main:app                # http://127.0.0.1:8000/mvp
```

Earlier node demos are still available:

- `python examples/run_n5_demo.py`, and likewise `run_n1_demo.py`, `run_n3_demo.py` and
  `run_n4_demo.py`.

## Documentation

- [README_N7.md](README_N7.md): stages, contracts, math, guardrails, API, N6 integration, tests.
- [docs/n7_technical_blueprint.md](docs/n7_technical_blueprint.md)
- [docs/n7_developer_sprint_breakdown.md](docs/n7_developer_sprint_breakdown.md)
- [docs/n7_llm_slm_dataset_guidance.md](docs/n7_llm_slm_dataset_guidance.md): future extensions only;
  no model runs at runtime.

## Baseline tests

The 169 baseline tests from `athena_n5_integrated` run here unchanged:

- the N0–N3 baseline files;
- `test_n4_metrology.py` and `test_n4_verification.py`;
- `test_n5_sourcing.py` and `test_n5_quotes.py`.

The N7 suites add to them. See [README_N7.md](README_N7.md#tests).
