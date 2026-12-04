# Navadmin

## ATHENA Data Quality Gateway

Nothing reaches Qdrant, the Digital Twin or a cross-node handoff unless the deterministic DQ
gateway (`rag/dq_gateway/`) admits it. That covers vendor artifacts, AI/LLM outputs, CAD/FEA
exports, supplier quotes, financial models and line telemetry. See
[docs/DQ_GATEWAY.md](docs/DQ_GATEWAY.md) for the pipeline, the DQ01–DQ27 rules, the API
(A01–A21) and the CLI workflow.

```bash
pip install -r requirements.txt
python -m pytest tests/                       # T01–T12 + integration tests
streamlit run dashboard/app.py                # "DQ Control Tower" tab
ATHENA_DQ_TOKENS='{"<token>": {"tenant_id": "demo", "actor_id": "demo.engineer"}}' ATHENA_DQ_DEMO=1 \
  uvicorn api.gateway_router:create_app_from_env --factory
```

## ATHENA N0 — Data Intelligence, Quality & Governance Gateway

`athena_n0_starter/` is a standalone FastAPI service. It gates every package before N1–N8 see it,
using six stages (N0.1 intake → N0.6 release), eight `*.v1` JSON Schema 2020-12 contracts and
durable, append-only storage. LLM extraction runs behind a rights-gated, schema-constrained
boundary. See [athena_n0_starter/README.md](athena_n0_starter/README.md).

```bash
cd athena_n0_starter && pip install -r requirements.txt && python -m pytest -q
```

## ATHENA N1 — Market & Opportunity Intelligence Engine

`athena_n1_integrated/` mounts N1 on the N0 gateway. N0-approved market and buyer evidence becomes
evidence-backed SAM estimates, heuristic buyer shortlists, risk flags and non-executing,
cost-ranked actions. Synthetic data never counts as verified SAM, and every N2/N6/N7 handoff is
re-checked and released through N0. See [athena_n1_integrated/README.md](athena_n1_integrated/README.md).

```bash
cd athena_n1_integrated && pip install -r requirements.txt && python -m pytest -q
python examples/run_local_demo.py && streamlit run dashboard/n1_dashboard.py
```

## ATHENA N3 — Design Intelligence & CAD/CAE Execution Engine

`athena_n3_integrated/` mounts N1, a minimal N2 PRD service and N3 on the N0 gateway. N3 locks an
N2-approved PRD into a baseline, plans work packages for three design scopes (schematic/PCB, circuit
simulation, mechanical/thermal) and runs KiCad CLI / ngspice in a sandbox or routes work to qualified
vendors. It verifies the native deliverables: ERC/DRC, worst-case corners, BOM and revision lineage.
A separate design authority approves them, and N3 releases N0-checked manifests to N4 and N5. Hard
safety findings always BLOCK, and a PRD revision invalidates dependent work. Rebuilt from the
specification. See [athena_n3_integrated/README.md](athena_n3_integrated/README.md).

```bash
cd athena_n3_integrated && pip install -r requirements.txt && python -m pytest -q
python examples/run_n3_demo.py
```

## ATHENA N4 — Quality, Verification & Reliability Engine

`athena_n4_integrated/` mounts N1, N2, N3, N4 and a minimal N8 receiver on the N0 gateway. N4 locks
N3-approved design revisions and builds a requirements-to-test matrix with 100 % safety-critical
coverage. It keeps a PFMEA and control plan with CAPA-verified actions, using a labelled custom
attention heuristic rather than AIAG-VDA AP unless a licensed table is configured.

N4 imports SCPI/VISA, accredited-lab, AOI and offline CSV evidence. It checks every reading for SI
units, expanded uncertainty, an in-date calibration and a guard band. When value ± U crosses a limit
the result is INDETERMINATE, never PASS. FAIL, INDETERMINATE, expired calibration, missing SOPs,
unmapped safety-critical requirements, tampered evidence and synthetic data presented as physical
all hard-BLOCK.

A separate, qualified test authority approves the exact evidence hash. N0-checked
`VERIFICATION_RELEASE` packages then go to N8, N6 and N7. Rebuilt from the specification. See
[athena_n4_integrated/README.md](athena_n4_integrated/README.md).

```bash
cd athena_n4_integrated && pip install -r requirements.txt && python -m pytest -q
python examples/run_n4_demo.py
```

## ATHENA N5 — Procurement, Supplier Intelligence & BOM Optimization Engine

`athena_n5_integrated/` mounts N1–N4, N5 and minimal N6 / N7 / N8 receivers on the N0 gateway. It
works in five steps:

1. **BOM lock.** N5 locks the N3-approved engineering BOM as exact-MPN lines.
2. **Supplier qualification.** It qualifies distributors, manufacturers and EMS / ODM partners:
   identity, Open Supply Hub sites, authorized-channel proof and a reviewer's attestation.
3. **Quotes.** It takes manual and signed EMS quotations, plus on-demand DigiKey / Mouser / Nexar
   lookups. The lookups are off by default, project-scoped and cached in memory only.
4. **Rejection before pricing.** Every offer meets a deterministic hard-rejection matrix *before* any
   costing, so a cheaper quotation can never override a BLOCK or REWORK.
5. **Costing.** Eligible offers are costed exactly in Decimal:
   Q_order = ⌈max(Q_required, MOQ) / pack⌉ × pack, at the applicable price break.

A separate procurement approver signs off the exact report and quote hashes, and N5 then releases
N0-recomputed **indicative material quote** drafts to N6 and N7. Revoking source rights in N0, or a
new BOM / PRD revision, blocks the downstream drafts. Rebuilt from the specification. See
[athena_n5_integrated/README.md](athena_n5_integrated/README.md).

```bash
cd athena_n5_integrated && pip install -r requirements.txt && python -m pytest -q
python examples/run_n5_demo.py      # 20 × ₹6.50 + ₹12 = ₹142, 10 × ₹9 + ₹12 = ₹102 → ₹244 indicative material quote
```

## ATHENA N7 — Finance, Costing & Working-Capital Intelligence Engine

`athena_n7_integrated/` mounts N0–N5 (vendored byte-identically), a new N6 commercial review and N7
finance on the N0 gateway, and serves a `/mvp` dashboard. N7 works in six stages:

1. **Ingestion.** It re-derives the material baseline from the N5 selected quotations and ingests
   separately evidenced NRE, EMS / testing, warranty, financing and added costs.
2. **Cost engineering.** It computes Revised Cost = Baseline + Additional + Contingency, the
   contribution margin, and P_min = Cost / (1 − Target Margin).
3. **Working capital.** It computes daily simulated cash over every receipt and payment date, checked
   against the buffer.
4. **Stress.** It runs an illustrative stress scenario.
5. **Guardrails.** Deterministic rules decide BLOCK > REWORK > INTERNAL_FINANCE_DRAFT_READY.
6. **Review.** An independent `finance_approver` quotes the exact assessment hash. N0 then recomputes
   the `FINANCE_DOSSIER` and releases it to N6 only.

N6 prices on N7's adjusted project cost and requires a controlled reassessment when N7 costs change.

The brief's "existing N0–N6 MVP" was not found anywhere in this workspace, so this was built on the
integrated line. Funding is simulated; there are no bank, ERP or tax integrations and nothing is
binding. See [athena_n7_integrated/README_N7.md](athena_n7_integrated/README_N7.md).

```bash
cd athena_n7_integrated && pip install -r requirements.txt && python -m pytest -q
python scripts/smoke_n7.py          # ₹2894 baseline + ₹260 + ₹157.70 contingency = ₹3311.70; margin 33.7660 %
```

## ATHENA N8 — Production Telemetry, Product Genealogy & Lifecycle Intelligence

`athena_n8_integrated/` completes the reference architecture. It holds N0–N7, vendored
byte-identically, and N8, which runs in six stages:

1. **Genealogy.** It tracks unit and component genealogy against the N3 BOM (exact MPN, lots), N5
   suppliers and N4 test releases.
2. **Telemetry.** It imports telemetry files (units, clocks, duplicates) behind N0's new
   `TELEMETRY_BATCH` gate.
3. **Warranty / RMA.** It checks duplicate claims and operating hours, and counts unique affected
   units.
4. **Anomalies and cohorts.** It flags provisional anomalies and groups units by cohort.
5. **Policy.** Deterministic rules decide the state, with strict synthetic / production separation.
6. **Feedback.** After an independent review, it releases **proposal-only** `LIFECYCLE_FEEDBACK` to
   N2 / N3 / N4 / N5 / N7 through N0.

The cohort, imports and analysis run with `N0_DEMO_API_KEY`; the independent review runs with a
separate `N0_APPROVER_KEY`. AI hypotheses are validated as untrusted input and never routed.

There is no live MQTT / OPC UA / MES connection, no live inference, no RUL model, no qualification
claim and no upstream mutation. See
[athena_n8_integrated/README_N8.md](athena_n8_integrated/README_N8.md).

```bash
cd athena_n8_integrated && pip install -r requirements.txt && python -m pytest -q
python scripts/smoke_n8.py          # 4-unit 24 V cohort: 1 provisional anomaly, 1 / 4 affected (fabricated arithmetic)
```

## ATHENA N6 v2 — Commercial Intelligence & Government Tender Execution Engine

N6 was upgraded **in place** inside `athena_n8_integrated/app/n6`; it is not a standalone app. From
v2 on, that repository owns `app/n6`, and `athena_n7_integrated` keeps the v1 commercial review. N6 v2
runs in six stages:

1. **Intake & amendments.** It takes in a synthetic tender and its hash-bound, consistent corrigenda.
2. **Compliance matrix.** It builds a clause-by-clause matrix of mandatory and preferred clauses.
   Each clause's `reviewer_owner` verifies it, and a claim goes stale when an amendment changes its
   clause.
3. **Evidence completeness.** It checks the required documents and evidence, and the bid and
   preparation deadlines.
4. **Commercial & risk.** It computes the margin against N7 policy on the reviewed N7 cost, and
   compares security + EMD with the simulated N7 cash headroom.
5. **Bid / no-bid & scenarios.** It recommends bid / no-bid and runs non-mutating pricing scenarios.
6. **Approval & packaging.** An independent `commercial_approver` reviews the result. N0 then
   recomputes a new `COMMERCIAL_PROPOSAL`, which is routed to no node, and locks a SHA-256-linked,
   version-locked internal bid package.

The output is a Nonbinding Commercial Proposal for internal review. Tender evidence, eligibility
declarations and approvals are synthetic. There is no GeM / CPPP or other portal connection, no
official eligibility verification, and no signing, submission, purchasing or banking. See
[athena_n8_integrated/README_N6.md](athena_n8_integrated/README_N6.md).

```bash
cd athena_n8_integrated
python scripts/smoke_n6_v2.py --with-n8   # ₹4,750 cost / ₹10,000 sales → 52.5 % margin, ₹700 exposure vs ₹2,250 headroom
```

## ATHENA data acquisition pipeline

`data_pipeline/` fetches, verifies and formats the 75 N0–N8 sources (SRC-001..SRC-075). It uses
isolated `data_lake/` partitions, immutable provenance manifests, and 12 hard promotion controls. See
[docs/DATA_PIPELINE.md](docs/DATA_PIPELINE.md). The source catalog is a reconstruction pending steward
verification.

```bash
python -m data_pipeline.cli --nodes N0..N8 --priority P0 --mode all --action plan
python -m pytest tests/test_dq_adversarial.py      # DQ-001..DQ-054
```
