"""Combined ATHENA N0–N8 entry point (N0 gateway, N1, N2, N3, N4, N5, N6 commercial intelligence & synthetic
government tender execution, N7 finance, N8 production telemetry, genealogy & lifecycle intelligence) plus the
``/mvp`` browser dashboard (``app/static/index.html``).

    uvicorn app.main:app     configuration from N0_*, N1, N3_*, N4_*, N5_*, N7_* and N8_* environment variables
    create_app(Settings(...), n3_settings=..., n5_settings=..., n7_settings=..., n8_settings=...)   tests

N0 (``app/gateway.py``) is the data-quality gate. N1 (``app/n1``), the minimal N2 PRD service
(``app/n2``), N3 (``app/n3``), N4 (``app/n4``), N5 (``app/n5``), N6 (``app/n6``), N7 (``app/n7``) and N8
(``app/n8``) are mounted on it through the gateway's extension hook, N8 last (it reads N3 BOMs, N4
releases, N5 suppliers / handoffs and N7 allowances, and proposes back to N2 / N3 / N4 / N5 / N7 through
N0 only). They share one database, object store, malware scanner, audit / approval chain and
authenticator. Node roles imply the N0 capabilities they need:

    analyst            → producer
    approver           → gateway_reviewer, release_manager
    service            → producer, node_service
    product_manager    → (none)                 author N2 PRDs
    product_authority  → gateway_reviewer, release_manager   release PRDs to N3
    design_engineer    → producer               N3 baseline, planning, routing, tool jobs, assessment
    vendor_submitter   → (none)                 deliver to work packages routed to its JWT vendor_id
    design_authority   → gateway_reviewer, release_manager   vendor onboarding, design review, N4/N5 release
    test_engineer      → producer               N4 intake, plans, PFMEA / CAPA, live capture, assessment
    lab_importer       → (none)                 lab reports, SCPI logs, AOI, CSV, calibration certificates
    quality_reviewer   → gateway_reviewer       SOP approval, calibration revocation, AOI adjudication, CAPA
    test_authority     → gateway_reviewer, release_manager   approve evidence hash + revision, N8/N6/N7 release
    quality_lead       → gateway_reviewer, release_manager   as test_authority, plus labs and qualifications
    lifecycle_operator → (none)                 N8 intake of released verification packages
    procurement_analyst  → producer             N5 BOM intake, supplier proposals, FX, quotes, lookups, reports
    supplier_quality     → (none)               N5 site verification and supplier qualification
    procurement_approver → gateway_reviewer, release_manager   approve report + quote hashes, N6 / N7 handoff
    commercial_operator  → (none)               N6 intake, terms, assessment, synthetic tender intake /
                                                amendments / claims / documents, pricing sensitivity
    commercial_approver  → gateway_reviewer, release_manager   N6 clause verification (as reviewer_owner) and
                                                the independent internal review that locks the nonbinding
                                                bid package (never a submission)
    finance_operator     → (none)               N7 intake of sourcing handoffs
    finance_analyst      → producer             N7 finance cases (analyze), feedback
    finance_approver     → gateway_reviewer, release_manager   independent N7 review of the exact
                                                assessment hash; releases the dossier to N6 only
    lifecycle_operator   → (none)               N8 intake of N4 verification releases
    lifecycle_analyst    → producer             N8 cohorts, telemetry / warranty imports, analysis, feedback
    lifecycle_reviewer   → gateway_reviewer, release_manager   independent N8 review; proposal-only releases

Separate demo authorization: ``N0_DEMO_API_KEY`` and ``N0_APPROVER_KEY`` (both, different, ≥ 16 chars)
become two static bearer identities in tenant ``N0_DEMO_TENANT`` (default ``demo``): the demo key is a
``lifecycle_analyst`` + ``commercial_operator`` (cannot review), the approver key a ``lifecycle_reviewer`` +
``commercial_approver`` (cannot import, analyze, record terms or claim tender evidence). JWT identities keep
working alongside them.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .config import Settings
from .gateway import create_app as create_gateway_app
from .models import utcnow
from .n1 import db as _n1_tables  # noqa: F401  registers the N1 tables on the shared metadata
from .n1.config import N1Settings
from .n1.router import install as install_n1
from .n2 import service as _n2_tables  # noqa: F401  registers the N2 tables
from .n2.router import install as install_n2
from .n3 import db as _n3_tables  # noqa: F401  registers the N3 tables
from .n3.config import N3Settings
from .n3.router import install as install_n3
from .n4 import db as _n4_tables  # noqa: F401  registers the N4 tables
from .n4.config import N4Settings
from .n4.router import install as install_n4
from .n5 import db as _n5_tables  # noqa: F401  registers the N5 tables
from .n5.config import N5Settings
from .n5.router import install as install_n5
from .n6 import commercial as _n6_commercial_tables  # noqa: F401  registers the N6 commercial tables
from .n6 import service as _n6_tables  # noqa: F401  registers the N6 tables
from .n6 import tender as _n6_tender_tables  # noqa: F401  registers the N6 v2 tender tables
from .n6.router import install as install_n6
from .n7 import db as _n7_finance_tables  # noqa: F401  registers the N7 finance tables
from .n7 import service as _n7_tables  # noqa: F401  registers the N7 tables
from .n7.config import N7Settings
from .n7.router import install as install_n7
from .n8 import db as _n8_lifecycle_tables  # noqa: F401  registers the N8 lifecycle tables
from .n8 import service as _n8_tables  # noqa: F401  registers the N8 intake tables
from .n8.config import N8Settings
from .n8.router import install as install_n8

NODE_ROLES = ["analyst", "approver", "service", "product_manager", "product_authority", "design_engineer",
              "vendor_submitter", "design_authority", "test_engineer", "lab_importer", "quality_reviewer",
              "test_authority", "quality_lead", "lifecycle_operator", "procurement_analyst", "supplier_quality",
              "procurement_approver", "commercial_operator", "finance_operator", "finance_analyst",
              "finance_approver", "lifecycle_analyst", "lifecycle_reviewer", "commercial_approver"]
NODE_ROLE_IMPLICATIONS = {
    "analyst": ["producer"], "approver": ["gateway_reviewer", "release_manager"],
    "service": ["producer", "node_service"], "product_manager": [],
    "product_authority": ["gateway_reviewer", "release_manager"], "design_engineer": ["producer"],
    "vendor_submitter": [], "design_authority": ["gateway_reviewer", "release_manager"],
    "test_engineer": ["producer"], "lab_importer": [], "quality_reviewer": ["gateway_reviewer"],
    "test_authority": ["gateway_reviewer", "release_manager"], "quality_lead": ["gateway_reviewer", "release_manager"],
    "lifecycle_operator": [], "procurement_analyst": ["producer"], "supplier_quality": [],
    "procurement_approver": ["gateway_reviewer", "release_manager"], "commercial_operator": [],
    "finance_operator": [], "finance_analyst": ["producer"],
    "finance_approver": ["gateway_reviewer", "release_manager"], "lifecycle_analyst": ["producer"],
    "lifecycle_reviewer": ["gateway_reviewer", "release_manager"],
    "commercial_approver": ["gateway_reviewer", "release_manager"]}
DEMO_IDENTITIES = {"demo": ("demo-operator", ["lifecycle_analyst", "commercial_operator"]),
                   "approver": ("demo-approver", ["lifecycle_reviewer", "commercial_approver"])}
MVP_HTML = Path(__file__).resolve().parent / "static" / "index.html"
# kept for callers of the N0 + N1 build
N1_ROLES = NODE_ROLES
N1_ROLE_IMPLICATIONS = NODE_ROLE_IMPLICATIONS


def with_node_roles(settings: Settings) -> Settings:
    roles = sorted(set(settings.extra_roles) | set(NODE_ROLES))
    implications = {**NODE_ROLE_IMPLICATIONS, **settings.role_implications}
    return settings.model_copy(update={"extra_roles": roles, "role_implications": implications})


with_n1_roles = with_node_roles


def with_demo_keys(settings: Settings, demo_key: Optional[str], approver_key: Optional[str],
                   tenant: str = "demo") -> Settings:
    """Map N0_DEMO_API_KEY / N0_APPROVER_KEY to two separate static identities (hashed in memory)."""
    if not demo_key and not approver_key:
        return settings
    if not demo_key or not approver_key:
        raise ValueError("N0_DEMO_API_KEY and N0_APPROVER_KEY must be set together")
    if demo_key == approver_key:
        raise ValueError("N0_DEMO_API_KEY and N0_APPROVER_KEY must differ: review needs separate authorization")
    if min(len(demo_key), len(approver_key)) < 16:
        raise ValueError("N0_DEMO_API_KEY and N0_APPROVER_KEY must be at least 16 characters")
    tokens = dict(settings.tokens)
    for key, kind in ((demo_key, "demo"), (approver_key, "approver")):
        pid, roles = DEMO_IDENTITIES[kind]
        tokens[key] = {"principal_id": pid, "tenant_id": tenant, "roles": roles, "clearance": "CONFIDENTIAL"}
    return settings.model_copy(update={"tokens": tokens})


def create_app(settings: Optional[Settings] = None, *, n1_settings: Optional[N1Settings] = None,
               n3_settings: Optional[N3Settings] = None, tool_runner=None, n4_settings: Optional[N4Settings] = None,
               n4_provider=None, n5_settings: Optional[N5Settings] = None, n5_transport=None,
               n7_settings: Optional[N7Settings] = None, n8_settings: Optional[N8Settings] = None, provider=None,
               clock: Callable[[], datetime] = utcnow, slm_provider=None, explainer_provider=None,
               connector_transport=None, limiter_factory=None, demo_api_key: Optional[str] = None,
               approver_key: Optional[str] = None, demo_tenant: Optional[str] = None) -> FastAPI:
    settings = with_node_roles(settings or Settings.from_env())
    settings = with_demo_keys(settings, demo_api_key or os.environ.get("N0_DEMO_API_KEY"),
                              approver_key or os.environ.get("N0_APPROVER_KEY"),
                              demo_tenant or os.environ.get("N0_DEMO_TENANT", "demo"))
    app = create_gateway_app(settings, provider=provider, clock=clock, extensions=[
        install_n1(n1_settings or N1Settings.from_env(), slm_provider=slm_provider,
                   explainer_provider=explainer_provider, transport=connector_transport,
                   limiter_factory=limiter_factory),
        install_n2(),
        install_n3(n3_settings or N3Settings.from_env(), runner=tool_runner),
        install_n4(n4_settings or N4Settings.from_env(), provider=n4_provider),
        install_n5(n5_settings or N5Settings.from_env(), transport=n5_transport),
        install_n6(),
        install_n7(n7_settings or N7Settings.from_env()),
        install_n8(n8_settings or N8Settings.from_env())])
    app.title = ("ATHENA N0–N8 — Data Quality Gateway, Market, Product and Design Intelligence, Quality & "
                 "Verification, Procurement & BOM Optimization, Commercial Intelligence & Tender Execution "
                 "(synthetic), Finance & Working Capital, and Production Telemetry, Product Genealogy & Lifecycle "
                 "Intelligence")

    @app.get("/mvp", response_class=HTMLResponse, include_in_schema=False)
    def mvp_dashboard() -> HTMLResponse:
        return HTMLResponse(MVP_HTML.read_text(encoding="utf-8"))
    return app


_app: Optional[FastAPI] = None


def __getattr__(name: str):   # lazy so importing app.main (tests, schema export) creates no database
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)


if __name__ == "__main__":  # pragma: no cover
    import uvicorn
    uvicorn.run("app.main:app", host=os.environ.get("N0_HOST", "127.0.0.1"), port=int(os.environ.get("N0_PORT", "8000")))
