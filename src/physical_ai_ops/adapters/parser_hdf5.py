from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import yaml
from pydantic import BaseModel, Field

from physical_ai_ops.schemas.models import IngestEvent, UnifiedEpisode


class Hdf5DatasetProfile(BaseModel):
    dataset_name: str = "generic_hdf5"
    default_hz: float = Field(default=30.0, gt=0.0)
    num_keyframes: int = Field(default=4, ge=0)
    keyframe_interval_sec: float | None = Field(default=None, gt=0.0)
    max_keyframes: int = Field(default=60, ge=1)
    qpos_key: str = "observations/qpos"
    effort_key: str | None = "observations/effort"
    action_key: str | None = "action"
    timestamps_key: str | None = "timestamps"
    camera_timestamps_key: str | None = "camera_timestamps"
    camera_key: str | None = "observations/images/cam_high"
    images_group_key: str | None = "observations/images"
    gripper_indices: list[int] = Field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: str | Path) -> Hdf5DatasetProfile:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls.model_validate(raw)


class GenericHdf5Parser:
    def __init__(self, profile: Hdf5DatasetProfile) -> None:
        self.profile = profile

    @classmethod
    def from_yaml(cls, path: str | Path) -> GenericHdf5Parser:
        return cls(Hdf5DatasetProfile.from_yaml(path))

    def can_parse(self, source_format: str) -> bool:
        return source_format == "hdf5"

    def parse(self, raw_bytes: bytes, event: IngestEvent) -> UnifiedEpisode:
        if not self.can_parse(event.source_format):
            raise ValueError(f"Unsupported format: {event.source_format}")

        p = self.profile
        with h5py.File(io.BytesIO(raw_bytes), "r") as handle:
            if p.qpos_key not in handle:
                raise ValueError(f"Missing dataset: {p.qpos_key}")

            qpos = np.asarray(handle[p.qpos_key][:], dtype=np.float64)
            num_steps = int(qpos.shape[0])
            num_joints = int(qpos.shape[1]) if qpos.ndim > 1 else 1

            if p.timestamps_key and p.timestamps_key in handle:
                timestamps_sec = [
                    float(t)
                    for t in np.asarray(handle[p.timestamps_key][:], dtype=np.float64)
                ]
            else:
                timestamps_sec = [round(i / p.default_hz, 6) for i in range(num_steps)]

            signals: dict[str, list[float]] = {
                "qpos_l2_norm": np.linalg.norm(qpos, axis=-1).tolist()
                if qpos.ndim > 1
                else np.abs(qpos).tolist(),
            }

            if p.effort_key and p.effort_key in handle:
                effort = np.asarray(handle[p.effort_key][:], dtype=np.float64)
                signals["effort_abs_max"] = (
                    np.max(np.abs(effort), axis=-1).tolist()
                    if effort.ndim > 1
                    else np.abs(effort).tolist()
                )

            if qpos.ndim > 1:
                for pos_idx, joint_idx in enumerate(p.gripper_indices):
                    if 0 <= joint_idx < num_joints:
                        signals[f"gripper_{pos_idx}_pos"] = qpos[:, joint_idx].tolist()

            if p.action_key and p.action_key in handle:
                action = np.asarray(handle[p.action_key][:], dtype=np.float64)
                if action.shape == qpos.shape:
                    signals["action_delta_norm"] = np.linalg.norm(
                        action - qpos, axis=-1
                    ).tolist()

            keyframes, keyframe_timestamps_sec = self._extract_keyframes(
                handle, timestamps_sec
            )
            cameras = (
                sorted(handle[p.images_group_key].keys())
                if p.images_group_key and p.images_group_key in handle
                else []
            )

            metadata: dict[str, Any] = {
                **event.metadata,
                "dataset_profile": p.dataset_name,
                "num_steps": num_steps,
                "num_joints": num_joints,
                "sim": bool(handle.attrs.get("sim", False)),
                "cameras": cameras,
                "source_hz": p.default_hz,
                "keyframe_timestamps_sec": keyframe_timestamps_sec,
            }

            if p.camera_timestamps_key and p.camera_timestamps_key in handle:
                metadata["camera_timestamps_sec"] = [
                    float(t)
                    for t in np.asarray(
                        handle[p.camera_timestamps_key][:], dtype=np.float64
                    )
                ]

        return UnifiedEpisode(
            episode_id=event.episode_id,
            robot_id=event.robot_id,
            site_id=event.site_id,
            zone_id=event.zone_id,
            robot_type=event.robot_type,
            control_mode=event.control_mode,
            policy_version=event.policy_version,
            timestamps_sec=timestamps_sec,
            keyframes=keyframes,
            signals=signals,
            metadata=metadata,
        )

    def _extract_keyframes(
        self, handle: h5py.File, timestamps_sec: list[float]
    ) -> tuple[list[bytes], list[float]]:
        cam_key = self.profile.camera_key
        if not cam_key or cam_key not in handle or not timestamps_sec:
            return [], []
        cam_ds = handle[cam_key]
        total_frames = len(cam_ds)
        if total_frames <= 0:
            return [], []

        ts = np.asarray(timestamps_sec[:total_frames], dtype=np.float64)
        if len(ts) < total_frames:
            ts = np.linspace(ts[0], ts[-1], num=total_frames)

        indices: list[int]
        if self.profile.keyframe_interval_sec is not None:
            interval = self.profile.keyframe_interval_sec
            start_t = float(ts[0])
            end_t = float(ts[-1])
            targets = np.arange(start_t, end_t + 1e-9, interval)
            picked = [int(np.argmin(np.abs(ts - target))) for target in targets]
            if end_t - float(ts[picked[-1]]) >= interval * 0.5:
                picked.append(total_frames - 1)
            elif len(picked) == 1 and total_frames > 1:
                picked.append(total_frames - 1)
            indices = list(dict.fromkeys(picked))
            if len(indices) > self.profile.max_keyframes:
                sub = np.linspace(0, len(indices) - 1, num=self.profile.max_keyframes, dtype=int)
                indices = [indices[int(i)] for i in sub]
        else:
            if self.profile.num_keyframes <= 0:
                return [], []
            count = min(self.profile.num_keyframes, total_frames)
            indices = [int(i) for i in np.linspace(0, total_frames - 1, num=count, dtype=int)]

        frames: list[bytes] = []
        frame_times: list[float] = []
        for idx in indices:
            raw = cam_ds[idx]
            if isinstance(raw, (bytes, bytearray, np.bytes_)):
                frames.append(bytes(raw).rstrip(b"\x00"))
            else:
                frames.append(np.asarray(raw).tobytes())
            frame_times.append(round(float(ts[idx]), 3))
        return frames, frame_times
