"""Phase 4 TDD Suite: Explainable Alerts & Inspection Prioritization Queue (Items 11, 12).

Covers:
- Item 11: Standardized `reason_code` enums (`CONDENSATION_DEWPOINT_CRITICAL`, `EWMA_MOISTURE_DRIFT`,
  `CUSUM_TEMP_SHIFT`, `SPATIAL_HOTSPOT_DETECTED`, `PEST_COUPLED_ANOMALY`, `SPOILAGE_HIGH_EXPOSURE`,
  `FORECAST_BREACH_IMMINENT`, `SENSOR_FAULT_FLATLINE`, etc.), bilingual plain-language `explanation`
  (EN + Telugu) citing exact values/baselines, structured JSON `evidence`, and `recommended_action`.
- Item 12: Transparent weighted `priority_score` (0-100) per zone/batch combining spoilage/pest risk,
  hotspot severity, condensation risk, EWMA/CUSUM drift, ARIMA breach ETA, cumulative exposure, and
  sensor reliability penalty, plus `GET /api/inspections/priority-queue` and 1-click "Mark Inspected"
  (`POST /api/inspections/mark-inspected`) writing directly to `inspection_logs` and `event_logs`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.alerts.explainable_alerts import (
    REASON_CODE_ENUMS,
    build_explainable_alert_metadata,
)
from backend.alerts.prioritization import compute_inspection_priority_queue
from backend.main import create_app
from backend.schemas import utc_now_iso


def _iso(base: datetime, *, minutes: float = 0.0) -> str:
    return utc_now_iso(base + timedelta(minutes=minutes))


def _has_telugu(text: str) -> bool:
    return any("\u0c00" <= ch <= "\u0c7f" for ch in text)


# ============================================================================
# ITEM 11: Standardized Reason Codes, Bilingual Explanations & JSON Evidence
# ============================================================================


def test_item11_standardized_reason_codes_bilingual_explanations_and_evidence() -> None:
    required_codes = {
        "CONDENSATION_DEWPOINT_CRITICAL",
        "EWMA_MOISTURE_DRIFT",
        "CUSUM_TEMP_SHIFT",
        "SPATIAL_HOTSPOT_DETECTED",
        "PEST_COUPLED_ANOMALY",
        "SPOILAGE_HIGH_EXPOSURE",
        "FORECAST_BREACH_IMMINENT",
        "SENSOR_FAULT_FLATLINE",
    }
    assert required_codes.issubset(set(REASON_CODE_ENUMS))

    # 1. Sensor flatline fault -> SENSOR_FAULT_FLATLINE
    f_meta = build_explainable_alert_metadata(
        zone_id="ZONE-UPPER",
        grain_type="paddy",
        risk_level="DATA_UNAVAILABLE",
        is_quarantined=True,
        quarantine_reason="FLATLINE",
        temp_c=28.4,
        rh_pct=61.0,
        moisture_pct=None,
        gas_ppm=None,
        dew_point_c=None,
        condensation_margin_c=None,
        condensation_tier=None,
        hotspot_confirmed=False,
        delta_spatial_c=0.0,
        pest_risk_score=None,
        spoilage_risk_score=None,
        indicator_flags=(),
        ewma_cusum=None,
        breach_eta_hours=None,
        exposure_degree_hours=0.0,
        reliability_score=62.0,
    )
    assert f_meta.reason_code == "SENSOR_FAULT_FLATLINE"
    assert "28.4" in f_meta.explanation_en or "FLATLINE" in f_meta.explanation_en.upper()
    assert _has_telugu(f_meta.explanation_te)
    assert _has_telugu(f_meta.recommended_action_te)
    assert f_meta.evidence["quarantine_reason"] == "FLATLINE"

    # 2. Critical dew-point spread (< 1.0°C) -> CONDENSATION_DEWPOINT_CRITICAL
    c_meta = build_explainable_alert_metadata(
        zone_id="ZONE-LOWER",
        grain_type="paddy",
        risk_level="HIGH",
        is_quarantined=False,
        quarantine_reason=None,
        temp_c=29.5,
        rh_pct=96.0,
        moisture_pct=16.8,
        gas_ppm=520.0,
        dew_point_c=28.8,
        condensation_margin_c=0.7,
        condensation_tier="CRITICAL",
        hotspot_confirmed=False,
        delta_spatial_c=0.4,
        pest_risk_score=18.0,
        spoilage_risk_score=84.0,
        indicator_flags=("SURFACE_CONDENSATION_HAZARD", "FUNGAL_MOLD_CONDITIONS"),
        ewma_cusum=None,
        breach_eta_hours=0.5,
        exposure_degree_hours=2.0,
        reliability_score=100.0,
    )
    assert c_meta.reason_code == "CONDENSATION_DEWPOINT_CRITICAL"
    assert "0.7" in c_meta.explanation_en and "28.8" in c_meta.explanation_en
    assert _has_telugu(c_meta.explanation_te)
    assert c_meta.evidence["condensation_margin_c"] == pytest.approx(0.7)

    # 3. Coupled insect hotspot + gas surge -> PEST_COUPLED_ANOMALY
    p_meta = build_explainable_alert_metadata(
        zone_id="ZONE-MID",
        grain_type="paddy",
        risk_level="HIGH",
        is_quarantined=False,
        quarantine_reason=None,
        temp_c=32.4,
        rh_pct=64.0,
        moisture_pct=13.1,
        gas_ppm=1320.0,
        dew_point_c=24.6,
        condensation_margin_c=7.8,
        condensation_tier="LOW",
        hotspot_confirmed=True,
        delta_spatial_c=5.4,
        pest_risk_score=81.5,
        spoilage_risk_score=29.0,
        indicator_flags=("INSECT_METABOLIC_SURGE",),
        ewma_cusum={"any_upward_breach": True, "active_drift_flags": ["TEMPERATURE_CUSUM"]},
        breach_eta_hours=3.5,
        exposure_degree_hours=6.2,
        reliability_score=99.0,
    )
    assert p_meta.reason_code == "PEST_COUPLED_ANOMALY"
    assert "1320" in p_meta.explanation_en and "5.4" in p_meta.explanation_en
    assert _has_telugu(p_meta.explanation_te)


# ============================================================================
# ITEM 12: Transparent Weighted Priority Score (0-100) & Ranking
# ============================================================================


def test_item12_inspection_priority_queue_weighted_ranking() -> None:
    zone_inputs = [
        {
            "batch_id": "PADDY-2026-01",
            "zone_id": "ZONE-UPPER",
            "spoilage_risk_score": 12.0,
            "pest_risk_score": 8.0,
            "hotspot_confirmed": False,
            "delta_spatial_c": 0.2,
            "condensation_tier": "NONE",
            "ewma_cusum_breach": False,
            "breach_eta_hours": None,
            "exposure_degree_hours": 0.0,
            "exposure_rh_hours": 0.0,
            "reliability_score": 100.0,
            "is_quarantined": False,
            "reason_code": "NORMAL_SAFE_BASELINE",
        },
        {
            "batch_id": "PADDY-2026-01",
            "zone_id": "ZONE-MID",
            "spoilage_risk_score": 78.0,
            "pest_risk_score": 82.0,
            "hotspot_confirmed": True,
            "delta_spatial_c": 5.8,
            "condensation_tier": "HIGH",
            "ewma_cusum_breach": True,
            "breach_eta_hours": 2.0,
            "exposure_degree_hours": 14.0,
            "exposure_rh_hours": 8.0,
            "reliability_score": 96.0,
            "is_quarantined": False,
            "reason_code": "PEST_COUPLED_ANOMALY",
        },
        {
            "batch_id": "PADDY-2026-01",
            "zone_id": "ZONE-LOWER",
            "spoilage_risk_score": 38.0,
            "pest_risk_score": 20.0,
            "hotspot_confirmed": False,
            "delta_spatial_c": 0.8,
            "condensation_tier": "MODERATE",
            "ewma_cusum_breach": True,
            "breach_eta_hours": 9.5,
            "exposure_degree_hours": 3.0,
            "exposure_rh_hours": 2.5,
            "reliability_score": 72.0,
            "is_quarantined": False,
            "reason_code": "EWMA_MOISTURE_DRIFT",
        },
    ]

    ranked = compute_inspection_priority_queue(zone_inputs)
    assert [item["zone_id"] for item in ranked] == ["ZONE-MID", "ZONE-LOWER", "ZONE-UPPER"]
    assert ranked[0]["rank"] == 1
    assert ranked[0]["priority_score"] > ranked[1]["priority_score"] > ranked[2]["priority_score"]
    assert 0.0 <= ranked[2]["priority_score"] <= ranked[0]["priority_score"] <= 100.0
    assert "breakdown" in ranked[0]
    assert _has_telugu(ranked[0]["urgency_label_te"])


# ============================================================================
# API INTEGRATION: Enriched Alerts + Priority Queue + "Mark Inspected" Action
# ============================================================================


def test_phase4_api_enriched_alerts_priority_queue_and_mark_inspected(tmp_path: Path) -> None:
    db_file = tmp_path / "phase4_api.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=30)

        # Stream 3 steps creating an active hotspot + pest gas anomaly on ZONE-MID
        for step in range(3):
            ts = _iso(now, minutes=step * 10)
            res = client.post(
                "/api/readings",
                json=[
                    {
                        "seq_id": step + 1,
                        "warehouse_id": "TS-DEMO-01",
                        "zone_id": "ZONE-UPPER",
                        "batch_id": "PADDY-2026-01",
                        "sensor_id": "ESP32-HW-U1",
                        "timestamp": ts,
                        "temperature_c": 28.0,
                        "humidity_pct": 61.0,
                        "grain_probe_temp_c": 28.3,
                        "gas_proxy_ppm": 435.0,
                        "source_mode": "esp32_hardware",
                        "buffered_offline": False,
                        "sensor_status": "ok",
                    },
                    {
                        "seq_id": step + 1,
                        "warehouse_id": "TS-DEMO-01",
                        "zone_id": "ZONE-MID",
                        "batch_id": "PADDY-2026-01",
                        "sensor_id": "ESP32-HW-M1",
                        "timestamp": ts,
                        "temperature_c": 34.8,
                        "humidity_pct": 76.0,
                        "grain_probe_temp_c": 39.2,
                        "grain_moisture_measured": 15.6,
                        "gas_proxy_ppm": 1350.0,
                        "source_mode": "esp32_hardware",
                        "buffered_offline": False,
                        "sensor_status": "ok",
                    },
                    {
                        "seq_id": step + 1,
                        "warehouse_id": "TS-DEMO-01",
                        "zone_id": "ZONE-LOWER",
                        "batch_id": "PADDY-2026-01",
                        "sensor_id": "ESP32-HW-L1",
                        "timestamp": ts,
                        "temperature_c": 27.6,
                        "humidity_pct": 63.0,
                        "grain_probe_temp_c": 27.9,
                        "gas_proxy_ppm": 460.0,
                        "source_mode": "esp32_hardware",
                        "buffered_offline": False,
                        "sensor_status": "ok",
                    },
                ],
            )
            assert res.status_code == 200

        # 1. Verify GET /api/alerts includes explainable reason_code, explanation (EN+TE), evidence, and recommended_action
        alerts = client.get("/api/alerts?status=OPEN").json()
        assert len(alerts) >= 1
        al = alerts[0]
        assert al["reason_code"] in REASON_CODE_ENUMS
        assert al["explanation"]["en"] and _has_telugu(al["explanation"]["te"])
        assert isinstance(al["evidence"], dict) and "zone_id" in al["evidence"]
        assert al["recommended_action"]["en"] and _has_telugu(al["recommended_action"]["te"])

        # 2. Verify GET /api/inspections/priority-queue ranks ZONE-MID #1
        pq_res = client.get("/api/inspections/priority-queue")
        assert pq_res.status_code == 200
        pq = pq_res.json()
        assert pq["queue"][0]["zone_id"] == "ZONE-MID"
        assert pq["queue"][0]["rank"] == 1
        assert pq["queue"][0]["priority_score"] > pq["queue"][1]["priority_score"]

        # 3. Verify 1-click "Mark Inspected" writes directly to inspection_logs and immutable event_logs
        mark_res = client.post(
            "/api/inspections/mark-inspected",
            json={
                "batch_id": "PADDY-2026-01",
                "zone_id": "ZONE-MID",
                "inspector_name": "M. Venkatesh (Shift Lead)",
                "notes": "Inspected Bay B stack core, activated exhaust relay & scheduled turning.",
            },
        )
        assert mark_res.status_code == 201
        mark_body = mark_res.json()
        assert mark_body["zone_id"] == "ZONE-MID"
        assert mark_body["inspection_id"] >= 1

        insp_list = client.get("/api/inspections").json()
        assert any(it["inspection_id"] == mark_body["inspection_id"] for it in insp_list)

        trace = client.get("/api/batches/PADDY-2026-01/traceability?format=json").json()
        assert any(
            ev["event_type"] == "INSPECTION" and "M. Venkatesh" in ev["actor"]
            for ev in trace["events"]
        )
