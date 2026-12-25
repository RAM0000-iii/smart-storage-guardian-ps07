r"""Field Grain Moisture Validation CLI (`field_check.py`).

Compares calibrated handheld moisture-meter or oven-dry laboratory measurements
from a CSV file against Smart Storage Guardian's frozen ASABE Modified Henderson
equilibrium moisture content (EMC) proxy (`compute_asabe_emc_pct` from `backend.risk_engine`).

Usage:
    .\.venv\Scripts\python.exe field_check.py field-template.csv
    .\.venv\Scripts\python.exe field_check.py field-template.csv --out backend/reports/field_validation.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path
from statistics import mean
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.risk_engine import compute_asabe_emc_pct  # noqa: E402
from backend.schemas import HONEST_DISCLAIMER, GrainType  # noqa: E402

REQUIRED_COLUMNS = (
    "sample_id",
    "batch_id",
    "zone_id",
    "timestamp_utc",
    "grain_type",
    "temperature_c",
    "humidity_pct",
    "measured_moisture_pct",
    "meter_model",
    "inspector",
)
SUPPORTED_GRAINS: set[str] = {"paddy", "wheat"}


def _iter_non_comment_lines(csv_path: Path) -> list[str]:
    lines: list[str] = []
    for raw_line in csv_path.read_text(encoding="utf-8-sig").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(raw_line)
    return lines


def evaluate_field_csv(csv_path: Path) -> dict[str, Any]:
    """Validate field CSV rows against `compute_asabe_emc_pct` and compute error metrics."""
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    clean_lines = _iter_non_comment_lines(csv_path)
    if not clean_lines:
        return {
            "source_csv": str(csv_path),
            "units": "wet basis percentage points",
            "sample_count": 0,
            "skipped_count": 0,
            "metrics": {"mae": None, "rmse": None, "bias": None, "max_error": None},
            "samples": [],
            "skipped": [],
            "disclaimer": HONEST_DISCLAIMER,
        }

    reader = csv.DictReader(clean_lines)
    if reader.fieldnames:
        reader.fieldnames = [str(f).strip() for f in reader.fieldnames]
    fieldnames = set(reader.fieldnames or [])
    core_required = ("sample_id", "temperature_c", "humidity_pct", "measured_moisture_pct")
    missing_cols = [col for col in core_required if col not in fieldnames]
    if missing_cols:
        raise ValueError(f"CSV is missing required columns: {', '.join(missing_cols)}")

    samples: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for idx, row in enumerate(reader, start=1):
        if row is None:
            continue
        sample_id = str(row.get("sample_id") or "").strip() or f"row-{idx}"
        grain_raw = str(row.get("grain_type") or "").strip().lower()
        if not grain_raw:
            skipped.append({"row": idx, "sample_id": sample_id, "reason": "Missing grain_type (must be paddy or wheat)"})
            continue
        if grain_raw not in SUPPORTED_GRAINS:
            skipped.append({"row": idx, "sample_id": sample_id, "reason": f"Unsupported grain_type '{grain_raw}'"})
            continue

        try:
            temp_c = float(str(row.get("temperature_c") or "").strip())
            rh_pct = float(str(row.get("humidity_pct") or "").strip())
            measured_raw = float(str(row.get("measured_moisture_pct") or "").strip())
        except ValueError:
            skipped.append({"row": idx, "sample_id": sample_id, "reason": "Missing or non-numeric sensor/moisture value"})
            continue

        basis = str(row.get("moisture_basis") or "wb").strip().lower()
        if basis not in {"wb", "db"}:
            skipped.append({"row": idx, "sample_id": sample_id, "reason": f"Invalid moisture_basis '{basis}' (use wb or db)"})
            continue

        if not (math.isfinite(temp_c) and math.isfinite(rh_pct) and math.isfinite(measured_raw)):
            skipped.append({"row": idx, "sample_id": sample_id, "reason": "Non-finite NaN/Inf numeric value"})
            continue

        measured_pct = (100.0 * measured_raw) / (100.0 + measured_raw) if basis == "db" else measured_raw

        if not (-10.0 <= temp_c <= 60.0):
            skipped.append({"row": idx, "sample_id": sample_id, "reason": f"temperature_c={temp_c} outside [-10, 60]°C"})
            continue
        if not (5.0 <= rh_pct <= 100.0):
            skipped.append({"row": idx, "sample_id": sample_id, "reason": f"humidity_pct={rh_pct} outside [5, 100]%"})
            continue
        if not (4.0 <= measured_pct <= 40.0):
            skipped.append({"row": idx, "sample_id": sample_id, "reason": f"measured_moisture_pct={measured_pct:.2f} outside [4, 40]% wb"})
            continue

        grain_type: GrainType = "wheat" if grain_raw == "wheat" else "paddy"
        estimated_emc = compute_asabe_emc_pct(temp_c, rh_pct, grain_type)
        signed_err = round(estimated_emc - measured_pct, 3)
        abs_err = round(abs(signed_err), 3)

        samples.append(
            {
                "sample_id": sample_id,
                "batch_id": str(row.get("batch_id") or "").strip() or "UNKNOWN",
                "zone_id": str(row.get("zone_id") or "").strip() or "UNKNOWN",
                "timestamp_utc": str(row.get("timestamp_utc") or "").strip(),
                "grain_type": grain_type,
                "temperature_c": round(temp_c, 2),
                "humidity_pct": round(rh_pct, 2),
                "measured_moisture_pct": round(measured_pct, 2),
                "estimated_emc_pct": round(estimated_emc, 2),
                "signed_error_pct": signed_err,
                "abs_error_pct": abs_err,
                "meter_model": str(row.get("meter_model") or "").strip(),
                "inspector": str(row.get("inspector") or "").strip(),
            }
        )

    if samples:
        signed_errors = [float(s["signed_error_pct"]) for s in samples]
        abs_errors = [float(s["abs_error_pct"]) for s in samples]
        metrics: dict[str, float | None] = {
            "mae": round(mean(abs_errors), 3),
            "rmse": round(mean(e * e for e in signed_errors) ** 0.5, 3),
            "bias": round(mean(signed_errors), 3),
            "max_error": round(max(abs_errors), 3),
        }
    else:
        metrics = {"mae": None, "rmse": None, "bias": None, "max_error": None}

    return {
        "source_csv": str(csv_path),
        "units": "wet basis percentage points (% wb)",
        "sample_count": len(samples),
        "skipped_count": len(skipped),
        "metrics": metrics,
        "samples": samples,
        "skipped": skipped,
        "disclaimer": HONEST_DISCLAIMER,
    }


def format_markdown_report(report: dict[str, Any]) -> str:
    """Render a clean Markdown summary table for terminal and Round 1 validation reports."""
    m = report["metrics"]
    n = report["sample_count"]
    sk = report["skipped_count"]
    fmt = lambda v: "N/A" if v is None else f"{v:.3f}%"
    fmt_signed = lambda v: "N/A" if v is None else f"{v:+.3f}%"

    lines = [
        "### Smart Storage Guardian — Field Moisture vs. ASABE EMC Proxy Check",
        "",
        f"- **Input CSV:** `{report['source_csv']}`",
        f"- **Valid Samples (`n`):** `{n}` (Skipped malformed/out-of-range rows: `{sk}`)",
        "",
        "| Metric (Wet Basis % Points) | Value |",
        "| :--- | ---: |",
        f"| **Sample Count (`n`)** | `{n}` |",
        f"| **Mean Absolute Error (MAE)** | `{fmt(m['mae'])}` |",
        f"| **Root Mean Square Error (RMSE)** | `{fmt(m['rmse'])}` |",
        f"| **Mean Signed Bias (Est − Measured)** | `{fmt_signed(m['bias'])}` |",
        f"| **Max Absolute Error** | `{fmt(m['max_error'])}` |",
    ]

    if report["samples"]:
        lines.extend(
            [
                "",
                "| Sample ID | Zone | Grain | Air Temp (°C) | RH (%) | Measured (% wb) | Est. EMC (% wb) | Error (Est − Meas) |",
                "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for s in report["samples"]:
            lines.append(
                f"| `{s['sample_id']}` | `{s['zone_id']}` | `{s['grain_type']}` | "
                f"`{s['temperature_c']:.2f}` | `{s['humidity_pct']:.2f}` | "
                f"`{s['measured_moisture_pct']:.2f}%` | `{s['estimated_emc_pct']:.2f}%` | "
                f"`{s['signed_error_pct']:+.2f}%` |"
            )

    if report["skipped"]:
        lines.append("")
        lines.append(
            "**Skipped Rows:** "
            + "; ".join(f"row {item['row']} (`{item['sample_id']}`: {item['reason']})" for item in report["skipped"])
        )

    lines.extend(
        [
            "",
            f"> **Note:** Estimated EMC is an equilibrium air-to-grain proxy (`compute_asabe_emc_pct`), not a direct grain-core probe. {report['disclaimer']}",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare physical grain moisture samples against Smart Storage Guardian's ASABE EMC proxy."
    )
    parser.add_argument(
        "csv_path",
        nargs="?",
        default="field-template.csv",
        help="Path to field moisture CSV file (default: field-template.csv).",
    )
    parser.add_argument(
        "--out",
        dest="out_json",
        default=None,
        help="Optional path to save full JSON validation output (e.g. backend/reports/field_validation.json).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when zero valid samples are evaluated.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    csv_file = Path(args.csv_path)
    report = evaluate_field_csv(csv_file)
    print(format_markdown_report(report))

    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"\nSaved JSON report -> {out_path}")
    if args.strict and report["sample_count"] == 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
