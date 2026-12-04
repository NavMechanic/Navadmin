"""N7 settings (``N7_*`` environment variables). Policy thresholds only: there are no bank, ERP, tax or
lender credentials because N7 has no such integrations."""
from __future__ import annotations

import os
from decimal import Decimal

from pydantic import BaseModel, Field


class N7Settings(BaseModel):
    min_contribution_margin_pct: Decimal = Field(default=Decimal("15"), ge=0, lt=100,
                                                 description="internal margin policy; below it the case is BLOCK")
    default_target_margin: Decimal = Field(default=Decimal("0.25"), ge=0, lt=Decimal("0.95"),
                                           description="target margin for P_min when the case gives none")

    @classmethod
    def from_env(cls) -> "N7Settings":
        env, kw = os.environ, {}
        if env.get("N7_MIN_CONTRIBUTION_MARGIN_PCT"):
            kw["min_contribution_margin_pct"] = Decimal(env["N7_MIN_CONTRIBUTION_MARGIN_PCT"])
        if env.get("N7_DEFAULT_TARGET_MARGIN"):
            kw["default_target_margin"] = Decimal(env["N7_DEFAULT_TARGET_MARGIN"])
        return cls(**kw)
