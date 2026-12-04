"""ATHENA N8 — Production Telemetry, Product Genealogy & Lifecycle Intelligence.

``lifecycle.py`` / ``engine.py`` implement N8.1–N8.6: unit and component genealogy against the N3 BOM and
N5 sourcing, telemetry ingestion behind the N0 TELEMETRY_BATCH quality gate, warranty / RMA intelligence,
provisional anomaly and cohort analysis, deterministic policy controls with strict synthetic / production
separation, and reviewed, proposal-only LIFECYCLE_FEEDBACK to N2 / N3 / N4 / N5 / N7. ``ai_guard.py``
validates untrusted AI hypothesis batches (no live inference). ``service.py`` keeps the intake of N4
verification releases (VERIFIED unit records and telemetry monitors).
"""
N8_VERSION = "1.0.0"
