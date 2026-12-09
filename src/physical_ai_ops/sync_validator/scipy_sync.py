from __future__ import annotations

import numpy as np
from scipy.interpolate import interp1d

from physical_ai_ops.schemas.models import (
    SyncedEpisode,
    SyncReport,
    UnifiedEpisode,
)


class ScipySyncValidator:
    def __init__(
        self,
        target_hz: float = 30.0,
        ok_threshold_ms: float = 15.0,
        max_skew_ms: float = 50.0,
    ) -> None:
        self.target_hz = target_hz
        self.ok_threshold_ms = ok_threshold_ms
        self.max_skew_ms = max_skew_ms

    def validate(self, episode: UnifiedEpisode) -> SyncedEpisode:
        ts = np.asarray(episode.timestamps_sec, dtype=np.float64)
        if ts.size == 0 or not np.all(np.isfinite(ts)):
            return self._failed(episode, 999.0, "Non-finite or empty timestamps")

        if ts.size > 1 and np.any(np.diff(ts) <= 0):
            return self._failed(episode, 999.0, "Non-monotonic timestamps")

        for name, values in episode.signals.items():
            arr = np.asarray(values, dtype=np.float64)
            if arr.size != ts.size or not np.all(np.isfinite(arr)):
                return self._failed(
                    episode,
                    999.0,
                    f"Signal '{name}' length mismatch or contains NaN/Inf",
                )

        skew_ms = self._compute_skew_ms(ts, episode)

        if skew_ms > self.max_skew_ms:
            return self._failed(
                episode,
                skew_ms,
                f"Clock skew {skew_ms:.2f}ms exceeds max {self.max_skew_ms:.1f}ms",
            )

        if skew_ms <= self.ok_threshold_ms:
            report = SyncReport(
                status="OK",
                clock_skew_ms=round(skew_ms, 3),
                resampled_target_hz=self.target_hz,
                dropped_frames=0,
                notes="Within sync threshold",
            )
            return SyncedEpisode(episode=episode, sync_report=report)

        resampled = self._resample_episode(episode, ts)
        report = SyncReport(
            status="WARN_CORRECTED",
            clock_skew_ms=round(skew_ms, 3),
            resampled_target_hz=self.target_hz,
            dropped_frames=max(0, len(episode.timestamps_sec) - len(resampled.timestamps_sec)),
            notes=f"Resampled to {self.target_hz:.1f}Hz via scipy linear interpolation",
        )
        return SyncedEpisode(episode=resampled, sync_report=report)

    def _compute_skew_ms(self, ts: np.ndarray, episode: UnifiedEpisode) -> float:
        jitter_ms = 0.0
        if ts.size > 1:
            expected_dt = 1.0 / self.target_hz
            jitter_ms = float(np.max(np.abs(np.diff(ts) - expected_dt)) * 1000.0)

        cam_ts_raw = episode.metadata.get("camera_timestamps_sec")
        cam_skew_ms = 0.0
        if isinstance(cam_ts_raw, list) and len(cam_ts_raw) > 0:
            cam_ts = np.asarray(cam_ts_raw, dtype=np.float64)
            common = min(ts.size, cam_ts.size)
            cam_skew_ms = float(np.max(np.abs(ts[:common] - cam_ts[:common])) * 1000.0)

        return max(jitter_ms, cam_skew_ms)

    def _resample_episode(
        self, episode: UnifiedEpisode, ts: np.ndarray
    ) -> UnifiedEpisode:
        if ts.size < 2:
            return episode
        dt = 1.0 / self.target_hz
        duration = float(ts[-1] - ts[0])
        num_new = max(2, int(round(duration * self.target_hz)) + 1)
        new_ts = np.linspace(float(ts[0]), float(ts[-1]), num=num_new)

        new_signals: dict[str, list[float]] = {}
        for name, values in episode.signals.items():
            interp_fn = interp1d(
                ts,
                np.asarray(values, dtype=np.float64),
                kind="linear",
                fill_value="extrapolate",
            )
            new_signals[name] = [float(v) for v in interp_fn(new_ts)]

        return episode.model_copy(
            update={
                "timestamps_sec": [round(float(t), 6) for t in new_ts],
                "signals": new_signals,
            }
        )

    def _failed(
        self, episode: UnifiedEpisode, skew_ms: float, notes: str
    ) -> SyncedEpisode:
        report = SyncReport(
            status="FAILED",
            clock_skew_ms=round(max(0.0, skew_ms), 3),
            resampled_target_hz=self.target_hz,
            dropped_frames=0,
            notes=notes,
        )
        return SyncedEpisode(episode=episode, sync_report=report)
