"""Smart Storage Guardian — Virtual IoT & Edge Simulator package (Member 1).

Uses lazy attribute exports so `python -m edge_sim.schema` and
`python -m edge_sim.runner` execute with zero runpy RuntimeWarnings.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "CONTRACT_FIELDS",
    "SCENARIO_NAMES",
    "SensorReading",
    "export_contract_example",
    "utc_now_iso",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from edge_sim import schema

        return getattr(schema, name)
    raise AttributeError(f"module 'edge_sim' has no attribute {name!r}")
