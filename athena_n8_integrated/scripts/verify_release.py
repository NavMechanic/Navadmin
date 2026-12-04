"""SHA-256 release verification manifest for athena_n8_integrated.

    python scripts/verify_release.py            # verify RELEASE_MANIFEST.sha256 (exit 1 on any mismatch)
    python scripts/verify_release.py --write    # regenerate it (release step, after every change)

The manifest is in ``sha256sum`` format (``<sha256>  <path>``) and covers the shipped tree: app, schemas,
migrations, scripts, docs, examples, tests and the top-level configuration / README files. Caches,
local databases and the manifest itself are excluded. ``sha256sum -c RELEASE_MANIFEST.sha256`` works
too (from the repository root).
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "RELEASE_MANIFEST.sha256"
DIRS = ("app", "schemas", "migrations", "scripts", "docs", "examples", "tests")
TOP = ("README.md", "README_N6.md", "README_N7.md", "README_N8.md", "alembic.ini", "pytest.ini", "requirements.txt")
SKIP_PARTS = {"__pycache__", ".pytest_cache", "var", ".mypy_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".db", ".sqlite", ".log"}


def tracked_files() -> list[str]:
    out = [t for t in TOP if (ROOT / t).is_file()]
    for d in DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            rel = p.relative_to(ROOT)
            if p.is_file() and not (set(rel.parts) & SKIP_PARTS) and p.suffix not in SKIP_SUFFIXES:
                out.append(rel.as_posix())
    return sorted(out)


def digest(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def write() -> int:
    lines = [f"{digest(f)}  {f}" for f in tracked_files()]
    MANIFEST.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(lines)} entries to {MANIFEST.name}")
    return 0


def verify() -> tuple[list[str], list[str], list[str]]:
    listed: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sha, _, rel = line.partition("  ")
            listed[rel] = sha
    mismatched = [r for r, sha in listed.items() if not (ROOT / r).is_file() or digest(r) != sha]
    unlisted = [f for f in tracked_files() if f not in listed]
    missing = [r for r in listed if not (ROOT / r).is_file()]
    return mismatched, unlisted, missing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    if args.write:
        return write()
    if not MANIFEST.exists():
        print("RELEASE_MANIFEST.sha256 is missing", file=sys.stderr)
        return 1
    mismatched, unlisted, missing = verify()
    for r in mismatched:
        print(f"MISMATCH {r}", file=sys.stderr)
    for r in unlisted:
        print(f"UNLISTED {r}", file=sys.stderr)
    if mismatched or unlisted:
        return 1
    print(f"OK: {len(tracked_files())} files match RELEASE_MANIFEST.sha256 ({len(missing)} missing)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
