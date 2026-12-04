"""SHA-256 file manifest for the N6 v2 release (``docs/N6V2_FILE_SHA256_MANIFEST.json``).

    python scripts/n6v2_file_manifest.py            # verify (exit 1 on any mismatch)
    python scripts/n6v2_file_manifest.py --write    # regenerate (release step, before verify_release --write)

Lists the whole N6 package and every file the N6 v2 upgrade added or changed in this repository (N0
commercial-proposal gate, migration 0008, schemas, dashboard, smoke script, tests and documentation) with
its SHA-256 and size.
Deterministic: no timestamps, sorted paths.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs" / "N6V2_FILE_SHA256_MANIFEST.json"
FILES = (
    "app/n6/__init__.py", "app/n6/commercial.py", "app/n6/router.py", "app/n6/service.py", "app/n6/tender.py",
    "app/n6/tender_engine.py", "app/n6/tender_models.py",
    "app/main.py", "app/models.py", "app/pipeline.py", "app/rules.py", "app/schema_export.py",
    "app/static/index.html",
    "migrations/env.py", "migrations/versions/0008_n6_v2_tender_execution_tables.py",
    "schemas/n6_commercial_assessment.schema.json", "schemas/payloads/CommercialProposalPayload.v1.schema.json",
    "schemas/openapi_combined_n0_n8_n6v2.json",
    "scripts/smoke_n6_v2.py", "scripts/n6v2_file_manifest.py", "scripts/verify_release.py",
    "tests/conftest.py", "tests/n6_support.py", "tests/test_n6_v2_controls.py", "tests/test_n0_sync.py",
    "README.md", "README_N6.md", "docs/N6_V2_IMPLEMENTATION_HANDOFF.md", "docs/N6_V2_RELEASE_NOTES.md",
)


def files() -> list[str]:
    return sorted(set(FILES) | {p.relative_to(ROOT).as_posix() for p in (ROOT / "schemas" / "n6").glob("*.json")})


def build() -> dict:
    entries = []
    for rel in files():
        data = (ROOT / rel).read_bytes()
        entries.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    body = {"schema_version": "N6V2FileManifest.v1", "release": "ATHENA N6 v2.0.0 — Commercial Intelligence & "
            "Government Tender Execution Engine (in athena_n8_integrated)", "algorithm": "SHA-256",
            "data_origin": "SYNTHETIC", "binding": False,
            "scope_note": "Synthetic tenders only; no GeM / CPPP / portal connection, official eligibility "
                          "verification, contract signature, external bid submission, purchasing or banking.",
            "generated_by": "scripts/n6v2_file_manifest.py --write", "files": entries}
    body["files_sha256"] = hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":"))
                                          .encode()).hexdigest()
    return body


def render(body: dict) -> str:
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def verify() -> list[str]:
    """Paths whose recorded hash differs (or the whole manifest when it is missing or out of date)."""
    if not MANIFEST.is_file():
        return [str(MANIFEST.relative_to(ROOT))]
    recorded = {f["path"]: f["sha256"] for f in json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]}
    current = {f["path"]: f["sha256"] for f in build()["files"]}
    return sorted(p for p in set(recorded) | set(current) if recorded.get(p) != current.get(p))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    if args.write:
        body = build()
        MANIFEST.write_text(render(body), encoding="utf-8")
        print(f"wrote {len(body['files'])} entries to {MANIFEST.relative_to(ROOT)}")
        return 0
    bad = verify()
    for p in bad:
        print(f"mismatch: {p}", file=sys.stderr)
    print("OK" if not bad else f"{len(bad)} mismatch(es)")
    return 1 if bad else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
