"""The SHA-256 release verification manifest matches the shipped tree (regenerate with
``python scripts/verify_release.py --write`` as the last release step)."""
from __future__ import annotations

import importlib.util

from conftest import ROOT


def _mod():
    spec = importlib.util.spec_from_file_location("verify_release", str(ROOT / "scripts" / "verify_release.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_release_manifest_verifies():
    mod = _mod()
    mismatched, unlisted, missing = mod.verify()
    assert (mismatched, unlisted, missing) == ([], [], [])
    lines = (ROOT / "RELEASE_MANIFEST.sha256").read_text().splitlines()
    assert all(len(line.split("  ", 1)[0]) == 64 for line in lines)
    assert any(line.endswith("  app/n8/engine.py") for line in lines)
    assert any(line.endswith("  schemas/openapi_combined_n0_n8_n6v2.json") for line in lines)


def test_n6v2_file_manifest_verifies():
    spec = importlib.util.spec_from_file_location("n6v2_file_manifest", str(ROOT / "scripts" / "n6v2_file_manifest.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.verify() == []
    import json
    doc = json.loads((ROOT / "docs" / "N6V2_FILE_SHA256_MANIFEST.json").read_text())
    paths = {f["path"] for f in doc["files"]}
    assert {"app/n6/tender.py", "app/n6/tender_engine.py", "schemas/n6/TenderIntake.schema.json",
            "scripts/smoke_n6_v2.py", "tests/test_n6_v2_controls.py", "README_N6.md"} <= paths
    assert doc["data_origin"] == "SYNTHETIC" and doc["binding"] is False
