"""Non-Blocking Background ARIMA & Isolation Forest Cache Worker (Guardrail #3).

Ensures `POST /api/readings` NEVER blocks on ARIMA fitting or Isolation Forest training:
- Maintains a thread-safe per-`(batch_id, zone_id)` forecast cache with versioned dirty flags.
- Schedules ARIMA refreshes asynchronously on a background `asyncio` worker task outside the POST response.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from starlette.concurrency import run_in_threadpool

from backend.analytics.arima_forecast import compute_arima_forecast_bundle
from backend.analytics.pest_spoilage import AsyncAnomalyScorer

logger = logging.getLogger("smart_storage.analytics_worker")


class AsyncAnalyticsCacheWorker:
    """Thread-safe asynchronous ARIMA + Isolation Forest cache coordinator."""

    def __init__(
        self,
        *,
        anomaly_scorer: AsyncAnomalyScorer,
        refresh_min_interval_sec: float = 4.0,
    ) -> None:
        self.anomaly_scorer = anomaly_scorer
        self._min_interval_sec = refresh_min_interval_sec
        self._lock = threading.RLock()
        self._forecast_cache: dict[tuple[str, str], tuple[float, int, dict[str, Any]]] = {}
        self._zone_version: dict[tuple[str, str], int] = {}
        self._inflight: set[tuple[str, str]] = set()
        self._pending_snapshots: dict[tuple[str, str], tuple[int, list[dict[str, Any]], str]] = {}

    def initialize(self) -> None:
        """Pre-fit default healthy Isolation Forest baseline once during app startup."""
        self.anomaly_scorer.fit_default_healthy_baseline()

    def _spawn_job(
        self,
        loop: asyncio.AbstractEventLoop,
        key: tuple[str, str],
        ver: int,
        samples_snapshot: list[dict[str, Any]],
        grain_type: str,
    ) -> None:
        batch_id, zone_id = key

        async def _bg_job() -> None:
            try:
                bundle = await run_in_threadpool(
                    compute_arima_forecast_bundle,
                    zone_id=zone_id,
                    samples=samples_snapshot,
                    grain_type=grain_type,
                )
                with self._lock:
                    existing = self._forecast_cache.get(key)
                    if existing is None or ver >= existing[1]:
                        self._forecast_cache[key] = (time.monotonic(), ver, bundle)
            except Exception as exc:
                logger.warning("Background ARIMA job failed for %s/%s: %s", batch_id, zone_id, exc)
            finally:
                trailing = None
                with self._lock:
                    trailing = self._pending_snapshots.pop(key, None)
                    if trailing is None:
                        self._inflight.discard(key)
                if trailing is not None:
                    t_ver, t_snap, t_grain = trailing
                    self._spawn_job(loop, key, t_ver, t_snap, t_grain)

        loop.create_task(_bg_job())

    def mark_dirty_and_schedule(
        self,
        *,
        batch_id: str,
        zone_id: str,
        samples_snapshot: list[dict[str, Any]],
        grain_type: str = "paddy",
    ) -> None:
        """O(1) non-blocking trigger called after ingestion; spawns background ARIMA refresh if due."""
        key = (batch_id, zone_id)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        with self._lock:
            ver = self._zone_version.get(key, 0) + 1
            self._zone_version[key] = ver
            cached = self._forecast_cache.get(key)
            now_mono = time.monotonic()
            if key in self._inflight:
                self._pending_snapshots[key] = (ver, samples_snapshot, grain_type)
                return
            if cached is not None and (now_mono - cached[0]) < self._min_interval_sec:
                return
            self._inflight.add(key)

        self._spawn_job(loop, key, ver, samples_snapshot, grain_type)

    async def get_or_compute_forecast(
        self,
        *,
        batch_id: str,
        zone_id: str,
        samples_loader: Callable[[], list[dict[str, Any]]],
        grain_type: str = "paddy",
    ) -> dict[str, Any]:
        """Return fresh cached ARIMA bundle or compute in threadpool on cache miss."""
        key = (batch_id, zone_id)
        with self._lock:
            cur_ver = self._zone_version.get(key, 0)
            cached = self._forecast_cache.get(key)
            if cached is not None and cached[1] >= cur_ver:
                return cached[2]

        samples = await run_in_threadpool(samples_loader)
        bundle = await run_in_threadpool(
            compute_arima_forecast_bundle,
            zone_id=zone_id,
            samples=samples,
            grain_type=grain_type,
        )
        with self._lock:
            existing = self._forecast_cache.get(key)
            if existing is None or cur_ver >= existing[1]:
                self._forecast_cache[key] = (time.monotonic(), cur_ver, bundle)
        return bundle

    def peek_cached_forecast(self, batch_id: str, zone_id: str) -> dict[str, Any] | None:
        with self._lock:
            cached = self._forecast_cache.get((batch_id, zone_id))
            return cached[2] if cached is not None else None

    def peek_cached_breach_eta(self, batch_id: str, zone_id: str) -> float | None:
        bundle = self.peek_cached_forecast(batch_id, zone_id)
        if bundle is None:
            return None
        return bundle.get("earliest_breach_eta_hours")
