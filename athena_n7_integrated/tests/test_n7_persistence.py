"""N7 / N6 commercial persistence: append-only tables enforced by triggers, hash-sealed assessments,
records that survive a restart, and Alembic revision 0006 (upgrade, triggers, no model drift)."""
from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DatabaseError

from app.config import Settings
from app.main import create_app
from app.n1.config import N1Settings
from app.n6.commercial import N6_COMMERCIAL_TABLES
from app.n7.db import N7_FINANCE_TABLES
from app.n7.finance import _hash
from app.n7.models import N7Assessment
from conftest import ISSUER, N1, ROOT, SECRET
from n7_support import PID


def _db_url(flow) -> str:
    return str(flow.c.app.state.settings.database_url)


def test_finance_tables_are_append_only(ready7):
    f = ready7
    f.analyze(f.case("PERSIST-1"))
    eng = create_engine(_db_url(f))
    with eng.connect() as conn:
        for table in N7_FINANCE_TABLES + N6_COMMERCIAL_TABLES:
            n = conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
            if not n:
                continue
            with pytest.raises(DatabaseError, match="append-only"):
                conn.execute(text(f"UPDATE {table} SET tenant_id = 'x'"))
            with pytest.raises(DatabaseError, match="append-only"):
                conn.execute(text(f"DELETE FROM {table}"))
    eng.dispose()


def test_assessment_hash_seals_the_stored_record(ready7):
    f = ready7
    a = f.analyze(f.case("PERSIST-2", contingency_rate="0.07"))
    stored = N7Assessment.model_validate(f.c.get(f"/v1/n7/projects/{PID}/assessment", "aud").json()["assessment"])
    assert _hash(stored.model_copy(update={"assessment_sha256": None}), "assessment_sha256") == a["assessment_sha256"]
    tampered = stored.model_copy(update={"cost": {**stored.cost, "revised_cost": "1.00"}, "assessment_sha256": None})
    assert _hash(tampered, "assessment_sha256") != a["assessment_sha256"]


def test_records_survive_an_app_restart(flow7, tmp_path):
    f = flow7
    f.finance_ready()
    a, rv = f.approved()
    s = f.c.app.state.settings
    app2 = create_app(Settings(database_url=s.database_url, storage_root=s.storage_root, tokens={}, jwt_secret=SECRET,
                               jwt_issuer=ISSUER), n1_settings=N1Settings(),
                      n3_settings=f.c.app.state.n3.settings)
    try:
        c2 = N1(TestClient(app2), app2)
        got = c2.get(f"/v1/n7/projects/{PID}/assessment", "aud").json()
        assert got["assessment"]["assessment_sha256"] == a["assessment_sha256"] and got["review"]["review_id"] == \
            rv["review_id"]
        assert c2.get(f"/v1/n7/projects/{PID}/handoff", "aud").json()["status"] == "LIVE"
    finally:
        app2.state.n3.worker.shutdown()


def test_alembic_0006_creates_the_tables_with_triggers_and_matches_the_models(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/mig.db"
    monkeypatch.setenv("N0_DATABASE_URL", url)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(cfg, "head")
    eng = create_engine(url)
    names = set(inspect(eng).get_table_names())
    assert set(N7_FINANCE_TABLES + N6_COMMERCIAL_TABLES) <= names
    with eng.connect() as conn:
        trig = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))}
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == "0006"
    for t in N7_FINANCE_TABLES + N6_COMMERCIAL_TABLES:
        assert {f"{t}_no_update", f"{t}_no_delete"} <= trig, t
    command.check(cfg)                                    # raises if the models drifted from the migrations
    command.downgrade(cfg, "0005")
    assert not set(N7_FINANCE_TABLES) & set(inspect(eng).get_table_names())
    eng.dispose()
