# ATHENA N0–N8 (integrated) — with N6 v2 Tender Execution and N8 Lifecycle Intelligence

This repository mounts the complete ATHENA reference architecture on the N0 data-quality gateway. All
nodes share one database, object store, audit / approval chain and authenticator. N8 closes the loop.
N6 was upgraded in place to the **N6 v2 Commercial Intelligence & Government Tender Execution
Engine**. It works on synthetic tenders only: there is no portal connection, and nothing is submitted,
signed, purchased or banked.

| Node | Package | Origin |
|---|---|---|
| N0 gateway | `app/gateway.py`, `app/*.py` | byte-identical to `athena_n0_starter` (now with TELEMETRY_BATCH, LIFECYCLE_FEEDBACK and COMMERCIAL_PROPOSAL) |
| N1 market intelligence | `app/n1` | byte-identical to `athena_n1_integrated` |
| N2 PRD, N3 design | `app/n2`, `app/n3` | byte-identical to `athena_n3_integrated` |
| N4 verification | `app/n4` | byte-identical to `athena_n4_integrated` |
| N5 procurement | `app/n5` | byte-identical to `athena_n5_integrated` |
| **N6 v2 commercial intelligence & tender execution** | `app/n6` | **owned here since v2.** See **[README_N6.md](README_N6.md)** |
| N7 finance | `app/n7` | byte-identical to `athena_n7_integrated` |
| **N8 lifecycle** | `app/n8` | **owned here.** See **[README_N8.md](README_N8.md)** |
| `/mvp` dashboard | `app/static/index.html` (formerly `mvp.html`) | N7 finance, **N6 v2 tender** and **N8 lifecycle** sections |

`tests/test_n0_sync.py` fails as soon as a vendored copy drifts. The combined OpenAPI spec is
`schemas/openapi_combined_n0_n8_n6v2.json`. `RELEASE_MANIFEST.sha256` (checked by
`scripts/verify_release.py` and `tests/test_release_manifest.py`) pins every shipped file by SHA-256.

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q                  # full N0–N8 suite
python scripts/smoke_n6_v2.py --with-n8   # synthetic tender: ₹4,750 cost / ₹10,000 sales → nonbinding package, then N8
python scripts/smoke_n8.py           # synthetic 4-unit 24 V cohort (fabricated arithmetic, proposal-only feedback)
python scripts/smoke_n7.py           # N7 finance chain
N0_DEMO_API_KEY=$(openssl rand -hex 16) N0_APPROVER_KEY=$(openssl rand -hex 16) uvicorn app.main:app   # /mvp
python scripts/verify_release.py     # SHA-256 release verification
```

## Documentation

- [README_N6.md](README_N6.md): N6 v2 stages, contracts, hash locking, guardrails, 12 paths, boundaries.
- [docs/N6_V2_IMPLEMENTATION_HANDOFF.md](docs/N6_V2_IMPLEMENTATION_HANDOFF.md),
  [docs/N6_V2_RELEASE_NOTES.md](docs/N6_V2_RELEASE_NOTES.md),
  [docs/N6V2_FILE_SHA256_MANIFEST.json](docs/N6V2_FILE_SHA256_MANIFEST.json)
- [README_N8.md](README_N8.md): stages, contracts, guardrails, API, boundaries, tests.
- [docs/n8_technical_blueprint.md](docs/n8_technical_blueprint.md)
- [docs/n8_developer_sprint_tasks.md](docs/n8_developer_sprint_tasks.md)
- [docs/n8_training_dataset_guidance.md](docs/n8_training_dataset_guidance.md)
- [docs/n8_vendor_io_contract.md](docs/n8_vendor_io_contract.md)
- [README_N7.md](README_N7.md) and the N7 docs (finance, vendored from `athena_n7_integrated`).

## Tests in this repository

- The 169 baseline tests (N0–N5).
- The N7 suites (engine, API, guardrails, approval, N6 integration, dashboard, end to end).
- `tests/test_n6_v2_controls.py` (N6 v2: amendments, compliance matrix, deadlines, pricing sensitivity,
  security exposure, hash locking, review, bid-package export, both smoke scripts).
- `tests/test_n8_lifecycle.py`.
- The vendoring check (`tests/test_n0_sync.py`) and the release-manifest check.
