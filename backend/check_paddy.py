"""Independent benchmark of the frozen paddy EMC proxy against published sorption isotherms (no fitting)."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import mean
from typing import Any

from backend.risk_engine import compute_asabe_emc_pct

# Table 5, Mathematical Modeling and Hysteresis of Sorption Isotherms for Paddy Rice Grains.
# (Temperature °C, RH %, desorption dry-basis %, adsorption dry-basis %)
source = "https://www.scielo.br/j/eagri/a/RpbvQcfvNM48Fxq4p4RywdH/?lang=en"
points = [
    (10, 13.3, 7.2, 6.5), (10, 40, 12.3, 11), (10, 59, 15.6, 14.5), (10, 81, 21.5, 20.6),
    (20, 12, 6.5, 5.8), (20, 35, 11.4, 10.2), (20, 55, 13.7, 12.6), (20, 75.5, 18.9, 18),
    (30, 11.2, 5.5, 5), (30, 32.4, 10.2, 9), (30, 47.2, 12.2, 11.1), (30, 75.6, 18.1, 17.2),
    (40, 11.5, 4.7, 4.1), (40, 32.1, 8.9, 8), (40, 49.8, 11.8, 10.7), (40, 75.4, 17.5, 16.6),
    (50, 11.4, 2.6, 2), (50, 31.4, 8, 7.1), (50, 46.3, 10.1, 9.2), (50, 74.5, 16, 15.3),
]


def report() -> dict[str, Any]:
    results: dict[str, Any] = {}
    for mode, index in [("desorption", 2), ("adsorption", 3), ("both", None)]:
        errors = [
            compute_asabe_emc_pct(row[0], row[1], "paddy") - 100.0 * row[i] / (100.0 + row[i])
            for row in points
            for i in ([index] if index else [2, 3])
        ]
        results[mode] = dict(
            n=len(errors),
            mae=round(mean(map(abs, errors)), 3),
            bias=round(mean(errors), 3),
            rmse=round(mean(e * e for e in errors) ** 0.5, 3),
            max_abs=round(max(map(abs, errors)), 3),
        )
    return dict(
        source=source,
        table=5,
        units="wet basis percentage points",
        conditions=20,
        metrics=results,
    )


if __name__ == "__main__":
    data = json.dumps(report(), indent=2)
    print(data)
    out_file = Path(__file__).with_name("reports").joinpath("paddy_emc.json")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(data + "\n", encoding="utf-8")
