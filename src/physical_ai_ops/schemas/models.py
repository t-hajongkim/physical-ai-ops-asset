from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

RobotType = Literal["arm", "humanoid", "amr", "other"]
ControlMode = Literal["vla", "rule_based"]
SourceFormat = Literal["hdf5", "jsonl", "mcap", "can"]
DataOrigin = Literal["real", "sim"]
SyncStatus = Literal["OK", "WARN_CORRECTED", "FAILED"]
Verdict = Literal["PASS", "INEFFICIENT_PASS", "FAIL"]


class IngestEvent(BaseModel):
    schema_version: str = "1.0"
    episode_id: str = Field(min_length=1)
    robot_id: str = Field(min_length=1)
    site_id: str = "default"
    zone_id: str = "default"
    robot_type: RobotType
    robot_model: str | None = None
    control_mode: ControlMode
    policy_version: str = "unknown"
    source_format: SourceFormat
    origin: DataOrigin = "real"
    blob_uri: str = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class UnifiedEpisode(BaseModel):
    episode_id: str = Field(min_length=1)
    robot_id: str = Field(min_length=1)
    site_id: str = "default"
    zone_id: str = "default"
    robot_type: RobotType
    control_mode: ControlMode
    policy_version: str = "unknown"
    timestamps_sec: list[float] = Field(min_length=1)
    keyframes: list[bytes] = Field(default_factory=list)
    signals: dict[str, list[float]] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SyncReport(BaseModel):
    status: SyncStatus
    clock_skew_ms: float = Field(ge=0.0)
    resampled_target_hz: float = Field(gt=0.0)
    dropped_frames: int = Field(default=0, ge=0)
    notes: str = ""


class SyncedEpisode(BaseModel):
    episode: UnifiedEpisode
    sync_report: SyncReport


class Level1Screening(BaseModel):
    episode_id: str = Field(min_length=1)
    model: str = Field(min_length=1)
    verdict: Verdict
    needs_deep_diagnosis: bool


class DiagnosisResult(BaseModel):
    episode_id: str = Field(min_length=1)
    site_id: str = "default"
    zone_id: str = "default"
    robot_type: RobotType
    control_mode: ControlMode
    policy_version: str = "unknown"
    verdict: Verdict
    needs_deep_diagnosis: bool
    level1_screening: Level1Screening | None = None
    level2_provider: str | None = None
    failure_window_sec: tuple[float, float] | None = None
    root_cause_category: str | None = None
    evidence: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_window(self) -> DiagnosisResult:
        if self.failure_window_sec is not None:
            start_sec, end_sec = self.failure_window_sec
            if end_sec < start_sec:
                raise ValueError(
                    f"end_sec ({end_sec}) must be >= start_sec ({start_sec})"
                )
        return self


class ActionProposal(BaseModel):
    schema_version: str = "1.0"
    hypothesis_id: str = Field(min_length=1)
    control_mode: ControlMode
    target_site_ids: list[str] = Field(default_factory=list)
    target_zone_ids: list[str] = Field(default_factory=list)
    target_policy_version: str = "unknown"
    evidence_episodes: int = Field(ge=1)
    target_root_cause: str = Field(min_length=1)
    sim_augmentation: dict[str, Any] | None = None
    rule_tuning: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _validate_mode_payload(self) -> ActionProposal:
        if self.control_mode == "vla" and not self.sim_augmentation:
            raise ValueError("control_mode='vla' requires sim_augmentation")
        if self.control_mode == "rule_based" and not self.rule_tuning:
            raise ValueError("control_mode='rule_based' requires rule_tuning")
        return self
