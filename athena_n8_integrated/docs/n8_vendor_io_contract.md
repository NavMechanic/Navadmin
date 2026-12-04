# N8 vendor I/O contract

This contract is for EMS partners, telemetry collectors and service partners who deliver files to
N8. All deliveries are **files** (JSON, UTF-8), imported by a `lifecycle_analyst` through the API.
N8 accepts no live MQTT, OPC UA or MES stream. The JSON Schemas in `schemas/` are normative.

## 1. Common rules

| Rule | Detail |
|---|---|
| Encoding | JSON, UTF-8. Decimals as strings (`"24.01"`), never floats. |
| Time | RFC 3339 with an explicit offset (`2027-03-01T10:00:00Z`). A reading without a time zone is rejected (`CLOCK_NAIVE`). |
| Identity | Serials, observation ids and case ids match `^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$`. They are unique per delivery and never reused. |
| Integrity | Each delivery carries the SHA-256 of the exact file sent (`source_file_sha256`). The same file is accepted once (`DUPLICATE_BATCH`). |
| Origin | `data_origin` is `SYNTHETIC` (demonstration) or `PRODUCTION`. A delivery must match the cohort's origin. Never mix the two in one file. |
| Rights | The N0 source named by the cohort must be APPROVED. Revocation stops further imports (`SOURCE_RIGHTS_REVOKED`). |

## 2. EMS → genealogy (`CohortCreate.units[]` = `UnitGenealogy`)

```json
{"serial": "PSU24-0001", "build_lot": "BL-2027-07", "design_revision": "B",
 "manufacturing": {"build_record_id": "BR-0001", "ems_supplier_id": "SUP-EMS-1",
                   "build_record_sha256": "<sha256 of the build traveller>", "station": "LINE-1",
                   "built_at": "2027-07-01T08:00:00Z"},
 "components": [{"line": 1, "mpn": "GRM32ER72A475KA88", "lot_code": "LOT-C-A", "date_code": "2725",
                 "supplier_id": "SUP-DIST-A", "quantity": 2}],
 "test_refs": [{"artifact_id": "VER-PSU-120W-N8", "revision": "A"}]}
```

These fields are checked:

- the BOM line must be populated, and the MPN exact (`normalize_mpn`: whitespace and case only);
- the supplier must equal the N5-sourced supplier for that line;
- `design_revision` must equal the BOM's;
- the EMS supplier must be N5-APPROVED for production;
- `test_refs` must be N0-released N4 VERIFICATION_RELEASE packages for the same design revision.

## 3. Collector → telemetry (`TelemetryBatch`)

```json
{"batch_ref": "TB-2027-07-15", "cohort_id": "N8C-…", "data_origin": "PRODUCTION", "transport": "FILE_IMPORT",
 "provenance": {"collector_id": "LOGGER-7", "gateway_id": "GW-1", "firmware": "1.4.2",
                "source_file_sha256": "<sha256>"},
 "received_at": "2027-07-16T00:00:00Z",
 "observations": [{"observation_id": "OBS-000001", "serial": "PSU24-0001", "sensor_id": "VOUT",
                   "quantity": "output_voltage_v", "value": "24.01", "unit": "V",
                   "timestamp": "2027-07-15T10:00:00Z", "operating_hours": "512"}]}
```

`quantity` is snake_case with a unit suffix (`_v`, `_a`, `_w`, `_c` …). `unit` must be in the N0
registry and match that dimension; for example `mV` is accepted for `_v` and converted exactly to V.

Per-reading rejection codes:

- `UNKNOWN_SERIAL`
- `UNIT_INVALID`, `UNIT_DIMENSION_MISMATCH`
- `CLOCK_NAIVE`, `CLOCK_FUTURE` (more than 5 min after `received_at`), `CLOCK_BEFORE_BUILD`
- `DUPLICATE_OBSERVATION`, `DUPLICATE_READING` (same serial, sensor and instant, also across files)

Accepted readings then pass the N0 TELEMETRY_BATCH gate. The batch status is `ACCEPTED`,
`PARTIALLY_ACCEPTED` or `REFUSED`.

## 4. Service partner → warranty / RMA (`WarrantyBatch`)

```json
{"batch_ref": "WB-2027-08", "cohort_id": "N8C-…", "data_origin": "PRODUCTION",
 "source": {"service_partner_id": "SVC-PARTNER-1", "source_file_sha256": "<sha256>"},
 "received_at": "2027-08-02T00:00:00Z",
 "cases": [{"case_id": "RMA-0001", "serial": "PSU24-0003", "claim_date": "2027-08-01",
            "failure_label": "OUTPUT_VOLTAGE_OUT_OF_SPEC", "symptom": "output drifts high under load",
            "operating_hours": "520", "diagnostic_status": "CONFIRMED",
            "diagnostic_evidence": ["SVC-REPORT-0001", "<sha256 of the teardown report>"],
            "service_cost": "180", "currency": "INR"}]}
```

`failure_label` must be one of:

- `NO_OUTPUT`
- `OUTPUT_VOLTAGE_OUT_OF_SPEC`
- `OVERHEATING`
- `INTERMITTENT_SHUTDOWN`
- `AUDIBLE_NOISE`
- `PHYSICAL_DAMAGE`
- `OTHER`

`diagnostic_status` is `REPORTED`, `UNDER_DIAGNOSIS`, `CONFIRMED`, `SIMULATED_CONFIRMED` or
`NO_FAULT_FOUND`. `SIMULATED_CONFIRMED` is allowed in synthetic deliveries only and `CONFIRMED` in
production only. CONFIRMED needs `diagnostic_evidence`.

Per-case rejection codes:

- `UNKNOWN_SERIAL`
- `DUPLICATE_CASE_ID`
- `DUPLICATE_CLAIM` (same unit and label within 30 days)
- `CLAIM_BEFORE_BUILD`
- `OPERATING_HOURS_IMPLAUSIBLE` (more than the hours since build)
- `SYNTHETIC_STATUS_INVALID`
- `CURRENCY_MISMATCH`

## 5. N8 → upstream (outbound, via N0 only)

Upstream nodes receive `LIFECYCLE_FEEDBACK` artifacts (`LCF-{project}-{node}@REV`), one per node,
through an N0 release manifest. Each carries:

- `proposal_only: true`, `auto_apply: false`;
- `engineering_qualification: NOT_ASSESSED`;
- `evidence_class`;
- the recomputable summary (population, cases, affected units, proportion, cost, allowance);
- proposals that each cite evidence ids.

Receiving nodes treat them as change *requests* in their own process. N8 never calls an upstream API.
