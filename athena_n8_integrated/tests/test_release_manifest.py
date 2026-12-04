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
    assert any(line.endswith("  schemas/openapi_combined_n0_n8.json") for line in lines)
