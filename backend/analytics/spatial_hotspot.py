"""Item 7: 3D Spatial Hotspot Detection (Median, MAD Modified Z-Score, Vertical Gradients & Persistence).

Maps all 6 thermal nodes across the 3D warehouse layout (`scene.js` sensor IDs `0..5`):
- `0`: Upper Air (`ZONE-UPPER`)
- `1`: Mid Air (`ZONE-MID`)
- `2`: Lower Air (`ZONE-LOWER`)
- `3`: Upper Core Probe (`ZONE-UPPER`)
- `4`: Mid Core Probe (`ZONE-MID`)
- `5`: Lower Core Probe (`ZONE-LOWER`)

Computes:
- Silo spatial median `T_median`
- `ΔT_spatial = T_node - T_median`
- MAD-based Modified Z-score: `M_i = 0.6745 * (T_node - T_median) / max(MAD, 0.35)`
- Vertical neighbor gradients (`T_mid - T_upper`, `T_mid - T_lower`)
- Requires both spatial divergence AND multi-step persistence (`>= min_persistence_steps`) to confirm a hotspot.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from statistics import median
from typing import Any

# Exact mapping to frontend/dist/scene.js `SENSORS` & `anchors` indices (0..5)
SCENE_NODE_INDEX: dict[tuple[str, str], int] = {
    ("ZONE-UPPER", "air"): 0,
    ("ZONE-MID", "air"): 1,
    ("ZONE-LOWER", "air"): 2,
    ("ZONE-UPPER", "core"): 3,
    ("ZONE-MID", "core"): 4,
    ("ZONE-LOWER", "core"): 5,
}


@dataclass(frozen=True, slots=True)
class SpatialHotspotResult:
    """3D spatial thermal divergence & persistence evaluation."""

    silo_median_temp_c: float | None
    mad_temp_c: float | None
    max_delta_spatial_c: float
    max_modified_z: float
    vertical_gradient_mid_upper_c: float
    vertical_gradient_mid_lower_c: float
    candidate_zone_id: str | None
    candidate_scene_node_id: int | None
    persistence_steps: int
    hotspot_confirmed: bool
    hotspot_zone_id: str | None
    hotspot_scene_node_id: int | None
    node_deltas_c: dict[str, float]


class SpatialHotspotDetector:
    """Stateful spatial hotspot detector requiring spatial outlier + consecutive persistence."""

    def __init__(
        self,
        *,
        min_persistence_steps: int = 2,
        delta_threshold_c: float = 3.0,
        mod_z_threshold: float = 2.5,
    ) -> None:
        self._min_persistence = max(1, int(min_persistence_steps))
        self._delta_thresh = float(delta_threshold_c)
        self._mod_z_thresh = float(mod_z_threshold)
        self._streak_by_batch: dict[str, dict[int, int]] = {}
        self._last_frame_result: dict[str, tuple[str, SpatialHotspotResult]] = {}

    def evaluate(
        self,
        zone_readings: Mapping[str, Mapping[str, Any]],
        *,
        batch_id: str = "DEFAULT",
        frame_key: str | None = None,
    ) -> SpatialHotspotResult:
        if frame_key is not None:
            cached_frame = self._last_frame_result.get(batch_id)
            if cached_frame is not None and cached_frame[0] == frame_key:
                return cached_frame[1]

        streaks = self._streak_by_batch.setdefault(batch_id, {})
        nodes: list[tuple[int, str, str, float]] = []
        zone_eff_temp: dict[str, float] = {}

        for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"):
            row = zone_readings.get(zid)
            if not row:
                continue
            t_air = row.get("temperature_c")
            t_core = row.get("grain_probe_temp_c")
            air_ok = t_air is not None and math.isfinite(float(t_air)) and (-10.0 <= float(t_air) <= 60.0)
            core_ok = t_core is not None and math.isfinite(float(t_core)) and (-10.0 <= float(t_core) <= 70.0)
            if air_ok:
                nodes.append((SCENE_NODE_INDEX[(zid, "air")], zid, f"{zid}:air", float(t_air)))
            if core_ok:
                nodes.append((SCENE_NODE_INDEX[(zid, "core")], zid, f"{zid}:core", float(t_core)))
            if core_ok and air_ok:
                zone_eff_temp[zid] = max(float(t_air), float(t_core))
            elif air_ok:
                zone_eff_temp[zid] = float(t_air)
            elif core_ok:
                zone_eff_temp[zid] = float(t_core)

        active_zone_count = len(zone_eff_temp)
        if len(nodes) < 2 or active_zone_count < 2:
            return SpatialHotspotResult(
                silo_median_temp_c=round(float(median([n[3] for n in nodes])), 2) if nodes else None,
                mad_temp_c=0.0 if nodes else None,
                max_delta_spatial_c=0.0,
                max_modified_z=0.0,
                vertical_gradient_mid_upper_c=0.0,
                vertical_gradient_mid_lower_c=0.0,
                candidate_zone_id=None,
                candidate_scene_node_id=None,
                persistence_steps=0,
                hotspot_confirmed=False,
                hotspot_zone_id=None,
                hotspot_scene_node_id=None,
                node_deltas_c={},
            )

        temps = [n[3] for n in nodes]
        med_t = float(median(temps))
        raw_mad = float(median([abs(v - med_t) for v in temps]))
        eff_mad = max(0.35, raw_mad)
        two_zone_gradient = (
            max(zone_eff_temp.values()) - min(zone_eff_temp.values())
            if active_zone_count == 2
            else 0.0
        )
        two_zone_grad_thresh = max(3.5, self._delta_thresh)

        node_deltas: dict[str, float] = {}
        best_node: tuple[int, str, str, float, float, float, bool] | None = None

        for node_id, zid, key_lbl, val_t in nodes:
            delta_s = round(val_t - med_t, 3)
            mod_z = round(0.6745 * delta_s / eff_mad, 3)
            node_deltas[key_lbl] = delta_s
            if active_zone_count >= 3:
                is_outlier = (delta_s >= self._delta_thresh) and (mod_z >= self._mod_z_thresh)
            else:
                # When 1 of 3 zones is offline, a 50/50 2-zone split inflates MAD to half the signal;
                # confirm localized divergence via spatial delta + cross-zone gradient + persistence.
                is_outlier = (delta_s >= self._delta_thresh) and (two_zone_gradient >= two_zone_grad_thresh)
            if is_outlier:
                streaks[node_id] = streaks.get(node_id, 0) + 1
            else:
                streaks[node_id] = 0

            if best_node is None or delta_s > best_node[4]:
                best_node = (node_id, zid, key_lbl, val_t, delta_s, mod_z, is_outlier)

        assert best_node is not None
        b_id, b_zone, _, _, b_delta, b_modz, b_is_outlier = best_node
        b_streak = streaks.get(b_id, 0)
        confirmed = bool(b_is_outlier and b_streak >= self._min_persistence)

        grad_mid_up = (
            round(zone_eff_temp["ZONE-MID"] - zone_eff_temp["ZONE-UPPER"], 2)
            if ("ZONE-MID" in zone_eff_temp and "ZONE-UPPER" in zone_eff_temp)
            else 0.0
        )
        grad_mid_lo = (
            round(zone_eff_temp["ZONE-MID"] - zone_eff_temp["ZONE-LOWER"], 2)
            if ("ZONE-MID" in zone_eff_temp and "ZONE-LOWER" in zone_eff_temp)
            else 0.0
        )

        result = SpatialHotspotResult(
            silo_median_temp_c=round(med_t, 2),
            mad_temp_c=round(raw_mad, 3),
            max_delta_spatial_c=round(b_delta, 2),
            max_modified_z=round(b_modz, 2),
            vertical_gradient_mid_upper_c=grad_mid_up,
            vertical_gradient_mid_lower_c=grad_mid_lo,
            candidate_zone_id=b_zone if b_streak > 0 else None,
            candidate_scene_node_id=b_id if b_streak > 0 else None,
            persistence_steps=b_streak,
            hotspot_confirmed=confirmed,
            hotspot_zone_id=b_zone if confirmed else None,
            hotspot_scene_node_id=b_id if confirmed else None,
            node_deltas_c=node_deltas,
        )
        if frame_key is not None:
            self._last_frame_result[batch_id] = (frame_key, result)
        return result

    def to_zone_dict(self, result: SpatialHotspotResult, zone_id: str) -> dict[str, Any]:
        zone_is_hotspot = result.hotspot_confirmed and result.hotspot_zone_id == zone_id
        return {
            "silo_median_temp_c": result.silo_median_temp_c,
            "mad_temp_c": result.mad_temp_c,
            "delta_spatial_c": result.node_deltas_c.get(
                f"{zone_id}:core",
                result.node_deltas_c.get(f"{zone_id}:air", 0.0),
            ),
            "max_delta_spatial_c": result.max_delta_spatial_c,
            "max_modified_z": result.max_modified_z,
            "vertical_gradient_mid_upper_c": result.vertical_gradient_mid_upper_c,
            "vertical_gradient_mid_lower_c": result.vertical_gradient_mid_lower_c,
            "persistence_steps": result.persistence_steps if result.candidate_zone_id == zone_id else 0,
            "hotspot_confirmed": zone_is_hotspot,
            "silo_hotspot_confirmed": result.hotspot_confirmed,
            "hotspot_zone_id": result.hotspot_zone_id,
            "hotspot_scene_node_id": result.hotspot_scene_node_id,
        }
