"""The /mvp browser dashboard: served without a token, self-contained (no external scripts), labelled as
simulated / nonbinding, with the cash-flow chart, independent review, table view and JSON export."""
from __future__ import annotations

import re


def test_mvp_dashboard_is_served(ready7):
    r = ready7.c.get("/mvp", None)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    html = r.text
    for el_id in ("chart", "cash-table", "btn-analyze", "btn-review", "btn-export", "tok-approver", "findings",
                  "handoff"):
        assert f'id="{el_id}"' in html, el_id
    assert "SIMULATED FUNDING" in html and "NONBINDING" in html and "not bank-verified" in html


def test_dashboard_is_self_contained_and_safe():
    from app.main import MVP_HTML
    html = MVP_HTML.read_text(encoding="utf-8")
    assert not re.search(r"<script[^>]+src=", html) and "<link" not in html
    assert "innerHTML" not in html                   # untrusted labels go through textContent
    assert "localStorage" not in html                # tokens are never persisted
    assert "prefers-color-scheme: dark" in html and 'data-theme="dark"' in html
    for path in ("/analyze", "/review", "/report", "/handoff", "/preview", "/v1/n7/health"):
        assert path in html, path
