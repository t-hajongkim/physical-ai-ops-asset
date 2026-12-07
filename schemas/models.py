from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class TelemetryEvent(BaseModel):
    episode_id: str
    robot_id: str
    task_name: str
    recorded_at_utc: datetime
    camera_hz: float = Field(gt=0)
    sensor_hz: float = Field(gt=0)
    raw_blob_uri: str
    video_blob_uri: str | None = None


class SyncReport(BaseModel):
    episode_id: str
    status: Literal["OK", "WARN_CORRECTED", "FAILED"]
    clock_skew_ms: float
    skew_corrected: bool
    resampled_target_hz: float = Field(gt=0)
    dropped_frames: int = Field(ge=0)
    missing_action_steps: int = Field(ge=0)
    synced_parquet_uri: str


class ScreeningResult(BaseModel):
    episode_id: str
    model: str
    verdict: Literal["NORMAL", "ANOMALY", "FAILED"]
    score: float = Field(ge=0.0, le=1.0)
    needs_deep_diagnosis: bool
    reason_summary: str = ""


class DiagnosisEvidence(BaseModel):
    visual: str
    sensor: str


class DiagnosisRecord(BaseModel):
    episode_id: str
    level1_screening: ScreeningResult
    level2_provider: str
    failed: bool
    failure_window_sec: tuple[float, float] | None = None
    root_cause_category: str
    evidence: DiagnosisEvidence
    confidence: float = Field(ge=0.0, le=1.0)


class LightingRandomization(BaseModel):
    intensity_range: tuple[float, float]
    angle_deg: tuple[float, float]


class MaterialRandomization(BaseModel):
    packaging: str
    roughness_range: tuple[float, float]


class DomainRandomization(BaseModel):
    lighting: LightingRandomization | None = None
    material: MaterialRandomization | None = None


class CosmosTransferSpec(BaseModel):
    prompt: str
    control_weight: float = Field(default=1.0, ge=0.0, le=2.0)


class ScenarioConfig(BaseModel):
    hypothesis_id: str
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    evidence_episodes: int = Field(ge=1)
    target_task: str
    base_scene_usd: str
    recommended_episodes: int = Field(ge=1)
    domain_randomization: DomainRandomization
    cosmos_transfer: CosmosTransferSpec | None = None
