"""Item 6: Stateful EWMA & Tabular CUSUM Abnormal Trend Detection Across 4 Streams.

Streams monitored per `(batch_id, zone_id)`:
- `temperature` (°C)
- `humidity` (% RH)
- `moisture` (% Grain Moisture / EMC)
- `gas` (ppm MQ135 / CO2 proxy)

Implements exact Statistical Process Control (SPC) equations:
- EWMA:
    Z_t = λ * X_t + (1 - λ) * Z_{t-1}
    σ_{Z_t} = σ_0 * sqrt( (λ / (2 - λ)) * (1 - (1 - λ)^{2t}) )
    UCL_t = μ_0 + L * σ_{Z_t},  LCL_t = μ_0 - L * σ_{Z_t}
- Tabular Two-Sided CUSUM:
    C_t^+ = max(0, X_t - (μ_0 + K) + C_{t-1}^+)
    C_t^- = max(0, (μ_0 - K) - X_t + C_{t-1}^-)
    Alarm when C_t^+ > h or C_t^- > h (where K = k_sigma * σ_0, h = h_sigma * σ_0)

Persists state cleanly to JSON / DB across backend restarts.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import AnalyticsStateRecord

# Grain-specific default baselines: (mu_0, sigma_0, lambda_ewma, L_sigma, k_sigma, h_sigma)
GRAIN_SPC_DEFAULTS: dict[str, dict[str, tuple[float, float, float, float, float, float]]] = {
    "paddy": {
        "temperature": (28.2, 0.75, 0.25, 2.8, 0.5, 4.2),
        "humidity": (63.0, 2.20, 0.25, 2.8, 0.5, 4.2),
        "moisture": (12.8, 0.35, 0.25, 2.7, 0.5, 4.0),
        "gas": (455.0, 28.0, 0.25, 2.9, 0.5, 4.5),
    },
    "wheat": {
        "temperature": (27.5, 0.80, 0.25, 2.8, 0.5, 4.2),
        "humidity": (60.0, 2.30, 0.25, 2.8, 0.5, 4.2),
        "moisture": (12.2, 0.35, 0.25, 2.7, 0.5, 4.0),
        "gas": (445.0, 28.0, 0.25, 2.9, 0.5, 4.5),
    },
}


@dataclass(slots=True)
class SPCStreamState:
    """Stateful EWMA + CUSUM parameters and running statistics for one sensor metric."""

    metric: str
    mu_0: float
    sigma_0: float
    lam: float = 0.25
    l_width: float = 2.8
    k_sigma: float = 0.5
    h_sigma: float = 4.2
    warmup_steps: int = 12
    step_count: int = 0
    z_t: float = 0.0
    ucl_t: float = 0.0
    lcl_t: float = 0.0
    c_plus: float = 0.0
    c_minus: float = 0.0
    ewma_breach: bool = False
    cusum_breach: bool = False
    drift_direction: str = "NONE"

    def update(self, x_val: float) -> SPCStreamState:
        if not math.isfinite(x_val):
            return self

        if self.step_count == 0:
            # Anchor initial center gently between grain default mu_0 and initial healthy observation
            if abs(x_val - self.mu_0) <= 2.2 * self.sigma_0:
                self.mu_0 = round(0.65 * self.mu_0 + 0.35 * x_val, 4)
            self.z_t = self.mu_0

        self.step_count += 1
        t = self.step_count
        lam = self.lam
        self.z_t = round(lam * x_val + (1.0 - lam) * self.z_t, 4)

        exact_factor = math.sqrt((lam / (2.0 - lam)) * (1.0 - ((1.0 - lam) ** (2 * t))))
        sigma_z = max(1e-6, self.sigma_0 * exact_factor)
        self.ucl_t = round(self.mu_0 + self.l_width * sigma_z, 4)
        self.lcl_t = round(self.mu_0 - self.l_width * sigma_z, 4)

        k_allowance = self.k_sigma * self.sigma_0
        h_thresh = self.h_sigma * self.sigma_0

        # Suppress premature SPC drift alarms & CUSUM windup during configurable warm-up period
        if self.step_count < max(1, int(self.warmup_steps)):
            self.ewma_breach = False
            self.cusum_breach = False
            self.drift_direction = "NONE"
            return self

        # Cap CUSUM accumulators to avoid permanent windup after a recovered excursion.
        cusum_cap = max(h_thresh * 4.0, 1e-3)
        self.c_plus = round(min(cusum_cap, max(0.0, x_val - (self.mu_0 + k_allowance) + self.c_plus)), 4)
        self.c_minus = round(min(cusum_cap, max(0.0, (self.mu_0 - k_allowance) - x_val + self.c_minus)), 4)

        # For grain storage risk, upward breaches (rising heat/moisture/RH/gas) are hazardous
        self.ewma_breach = bool(self.z_t > self.ucl_t)
        self.cusum_breach = bool(self.c_plus > h_thresh)

        if self.z_t > self.ucl_t or self.c_plus > h_thresh:
            self.drift_direction = "UPWARD_DRIFT"
        elif self.z_t < self.lcl_t or self.c_minus > h_thresh:
            self.drift_direction = "DOWNWARD_DRIFT"
        else:
            self.drift_direction = "NONE"
        return self

    def to_summary_dict(self) -> dict[str, Any]:
        h_thresh = round(self.h_sigma * self.sigma_0, 4)
        return {
            "metric": self.metric,
            "step_count": self.step_count,
            "warmup_steps": self.warmup_steps,
            "warmup_complete": self.step_count >= max(1, int(self.warmup_steps)),
            "baseline_mu": round(self.mu_0, 3),
            "ewma_z": round(self.z_t, 3),
            "ucl": round(self.ucl_t, 3),
            "lcl": round(self.lcl_t, 3),
            "cusum_pos": round(self.c_plus, 3),
            "cusum_neg": round(self.c_minus, 3),
            "cusum_h": h_thresh,
            "ewma_breach": self.ewma_breach,
            "cusum_breach": self.cusum_breach,
            "drift_direction": self.drift_direction,
        }


class EWMACusumManager:
    """Multi-zone stateful EWMA + CUSUM manager with disk/JSON persistence across restarts."""

    def __init__(
        self,
        *,
        grain_type: str = "paddy",
        persist_path: Path | None = None,
        warmup_steps: int = 12,
    ) -> None:
        self._grain_type = "wheat" if grain_type == "wheat" else "paddy"
        self._persist_path = persist_path
        self._warmup_steps = max(1, int(warmup_steps))
        self._streams: dict[tuple[str, str, str], SPCStreamState] = {}
        self._dirty_keys: set[tuple[str, str, str]] = set()
        if self._persist_path is not None and self._persist_path.exists():
            self.load_from_disk()

    def _make_default_stream(self, metric: str, grain_type: str | None = None) -> SPCStreamState:
        gt = "wheat" if (grain_type or self._grain_type) == "wheat" else "paddy"
        mu_0, sig_0, lam, l_w, k_s, h_s = GRAIN_SPC_DEFAULTS[gt][metric]
        return SPCStreamState(
            metric=metric,
            mu_0=mu_0,
            sigma_0=sig_0,
            lam=lam,
            l_width=l_w,
            k_sigma=k_s,
            h_sigma=h_s,
            warmup_steps=self._warmup_steps,
            z_t=mu_0,
            ucl_t=mu_0 + l_w * sig_0 * math.sqrt(lam / (2.0 - lam)),
            lcl_t=mu_0 - l_w * sig_0 * math.sqrt(lam / (2.0 - lam)),
        )

    def get_stream_state(self, batch_id: str, zone_id: str, metric: str) -> SPCStreamState | None:
        return self._streams.get((batch_id, zone_id, metric))

    def reset_zone(self, batch_id: str, zone_id: str) -> None:
        for m in ("temperature", "humidity", "moisture", "gas"):
            self._streams.pop((batch_id, zone_id, m), None)

    def update_zone(
        self,
        *,
        batch_id: str,
        zone_id: str,
        temperature_c: float | None,
        humidity_pct: float | None,
        moisture_pct: float | None,
        gas_ppm: float | None,
        grain_type: str | None = None,
    ) -> dict[str, SPCStreamState]:
        inputs = {
            "temperature": temperature_c,
            "humidity": humidity_pct,
            "moisture": moisture_pct,
            "gas": gas_ppm,
        }
        out: dict[str, SPCStreamState] = {}
        for metric, raw_val in inputs.items():
            key = (batch_id, zone_id, metric)
            st = self._streams.get(key)
            if st is None:
                st = self._make_default_stream(metric, grain_type)
                self._streams[key] = st
            if raw_val is not None and math.isfinite(float(raw_val)):
                st.update(float(raw_val))
                self._dirty_keys.add(key)
            out[metric] = st
        return out

    def get_zone_summary(self, batch_id: str, zone_id: str) -> dict[str, Any]:
        metrics_out: dict[str, Any] = {}
        any_breach = False
        active_drifts: list[str] = []
        for metric in ("temperature", "humidity", "moisture", "gas"):
            st = self._streams.get((batch_id, zone_id, metric))
            if st is not None:
                d = st.to_summary_dict()
                metrics_out[metric] = d
                if st.drift_direction == "UPWARD_DRIFT" and (st.ewma_breach or st.cusum_breach):
                    any_breach = True
                    tag = f"{metric.upper()}_{'CUSUM' if st.cusum_breach else 'EWMA'}"
                    active_drifts.append(tag)
        return {
            "any_upward_breach": any_breach,
            "active_drift_flags": active_drifts,
            "streams": metrics_out,
        }

    def save_to_disk(self, target_path: Path | None = None) -> None:
        path = target_path or self._persist_path
        if path is None:
            return
        payload = {
            f"{b}|{z}|{m}": asdict(st)
            for (b, z, m), st in self._streams.items()
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def load_from_disk(self, source_path: Path | None = None) -> None:
        path = source_path or self._persist_path
        if path is None or not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            valid_fields = {f.name for f in fields(SPCStreamState)}
            for compound_key, state_dict in raw.items():
                parts = str(compound_key).split("|", 2)
                if len(parts) == 3 and isinstance(state_dict, dict):
                    filtered = {k: v for k, v in state_dict.items() if k in valid_fields}
                    self._streams[(parts[0], parts[1], parts[2])] = SPCStreamState(**filtered)
        except Exception:
            pass

    def load_from_db(self, db: Session) -> int:
        """Hydrate persisted EWMA/CUSUM stream states from the `analytics_states` table."""
        rows = db.execute(select(AnalyticsStateRecord)).scalars().all()
        valid_fields = {f.name for f in fields(SPCStreamState)}
        loaded = 0
        for row in rows:
            try:
                state_dict = json.loads(row.state_json)
                if not isinstance(state_dict, dict):
                    continue
                filtered = {k: v for k, v in state_dict.items() if k in valid_fields}
                key = (str(row.batch_id), str(row.zone_id), str(row.metric_name))
                self._streams[key] = SPCStreamState(**filtered)
                loaded += 1
            except Exception:
                continue
        return loaded

    def save_to_db(self, db: Session, *, only_dirty: bool = False) -> int:
        """Persist EWMA/CUSUM stream states into `analytics_states` (caller commits)."""
        keys = list(self._dirty_keys) if only_dirty else list(self._streams.keys())
        if not keys:
            return 0
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        state_keys = [f"{b}|{z}|{m}" for b, z, m in keys if (b, z, m) in self._streams]
        if not state_keys:
            return 0
        existing_map = {
            r.state_key: r
            for r in db.execute(
                select(AnalyticsStateRecord).where(AnalyticsStateRecord.state_key.in_(state_keys))
            )
            .scalars()
            .all()
        }
        saved = 0
        for key in keys:
            st = self._streams.get(key)
            if st is None:
                continue
            b_id, z_id, m_name = key
            s_key = f"{b_id}|{z_id}|{m_name}"
            payload_str = json.dumps(asdict(st), ensure_ascii=False, allow_nan=False, sort_keys=True)
            rec = existing_map.get(s_key)
            if rec is None:
                db.add(
                    AnalyticsStateRecord(
                        state_key=s_key,
                        batch_id=b_id,
                        zone_id=z_id,
                        metric_name=m_name,
                        state_json=payload_str,
                        updated_at=now_iso,
                    )
                )
            else:
                rec.state_json = payload_str
                rec.updated_at = now_iso
            self._dirty_keys.discard(key)
            saved += 1
        return saved
