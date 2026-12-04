"""N8 settings (``N8_*`` environment variables): training-readiness thresholds and import limits.

There are no MQTT / OPC UA / MES endpoints or model credentials here: N8 has no live ingestion and no
live inference.
"""
from __future__ import annotations

import os

from pydantic import BaseModel, Field


class N8Settings(BaseModel):
    min_production_units: int = Field(default=200, ge=1, description="training readiness: distinct real units")
    min_units_with_telemetry: int = Field(default=100, ge=1)
    min_production_readings: int = Field(default=50_000, ge=1)
    min_confirmed_failures_per_label: int = Field(default=20, ge=1,
                                                  description="real CONFIRMED affected units per failure label")
    min_failure_labels: int = Field(default=1, ge=1)

    @classmethod
    def from_env(cls) -> "N8Settings":
        kw = {}
        for name in cls.model_fields:
            v = os.environ.get(f"N8_{name.upper()}")
            if v:
                kw[name] = int(v)
        return cls(**kw)
