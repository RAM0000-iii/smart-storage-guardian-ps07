"""Compatibility bridge delegating directly to the self-contained `backend.risk_engine`."""

from __future__ import annotations

from backend.risk_engine import (
    build_fault_risk,
    build_hardware_twin,
    build_stale_or_missing_risk,
    evaluate_history_stream,
    evaluate_zone,
    get_risk_engine_status as get_ml_engine_status,
    warmup_risk_engine as warmup_ml_engine,
)

__all__ = [
    "build_fault_risk",
    "build_hardware_twin",
    "build_stale_or_missing_risk",
    "evaluate_history_stream",
    "evaluate_zone",
    "get_ml_engine_status",
    "warmup_ml_engine",
]
