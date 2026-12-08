from __future__ import annotations

import json
from typing import Any

from physical_ai_ops.schemas.models import (
    ActionProposal,
    DiagnosisResult,
    IngestEvent,
    Level1Screening,
    SyncedEpisode,
    SyncReport,
    UnifiedEpisode,
)


class InMemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.saved: dict[str, Any] = {}

    def upload_raw(self, path: str, data: bytes) -> str:
        self.blobs[path] = data
        return path

    def read_bytes(self, path: str) -> bytes:
        return self.blobs[path]

    def save_json(self, path: str, data: dict[str, Any]) -> str:
        self.saved[path] = json.dumps(data, ensure_ascii=False, indent=2)
        return path

    def save_yaml(self, path: str, data: dict[str, Any]) -> str:
        self.saved[path] = data
        return path


class InMemoryEventBus:
    def __init__(self) -> None:
        self._queue: list[IngestEvent] = []

    def publish(self, event: IngestEvent) -> None:
        self._queue.append(event)

    def consume(self) -> list[IngestEvent]:
        events = list(self._queue)
        self._queue.clear()
        return events


class MockDataParser:
    def can_parse(self, source_format: str) -> bool:
        return True

    def parse(self, raw_bytes: bytes, event: IngestEvent) -> UnifiedEpisode:
        is_fail = "fail" in event.episode_id
        return UnifiedEpisode(
            episode_id=event.episode_id,
            robot_id=event.robot_id,
            site_id=event.site_id,
            zone_id=event.zone_id,
            robot_type=event.robot_type,
            control_mode=event.control_mode,
            policy_version=event.policy_version,
            timestamps_sec=[0.0, 4.2, 5.8],
            keyframes=[b"frame_0", b"frame_mid", b"frame_end"],
            signals={"effort": [0.8, 0.7, 0.1] if is_fail else [0.8, 0.8, 0.8]},
            metadata={**event.metadata, "raw_size": len(raw_bytes)},
        )


class PassThroughSync:
    def validate(self, episode: UnifiedEpisode) -> SyncedEpisode:
        is_fail = "fail" in episode.episode_id
        report = SyncReport(
            status="WARN_CORRECTED" if is_fail else "OK",
            clock_skew_ms=52.0 if is_fail else 0.0,
            resampled_target_hz=30.0,
            dropped_frames=1 if is_fail else 0,
        )
        return SyncedEpisode(episode=episode, sync_report=report)


class MockDiagnostics:
    def screen_level1(self, synced: SyncedEpisode) -> Level1Screening:
        ep = synced.episode
        if "fail" in ep.episode_id:
            return Level1Screening(
                episode_id=ep.episode_id,
                model="mock-l1",
                verdict="INEFFICIENT_PASS",
                needs_deep_diagnosis=True,
            )
        return Level1Screening(
            episode_id=ep.episode_id,
            model="mock-l1",
            verdict="PASS",
            needs_deep_diagnosis=False,
        )

    def diagnose_level2(
        self, synced: SyncedEpisode, l1: Level1Screening
    ) -> DiagnosisResult:
        ep = synced.episode
        return DiagnosisResult(
            episode_id=ep.episode_id,
            site_id=ep.site_id,
            zone_id=ep.zone_id,
            robot_type=ep.robot_type,
            control_mode=ep.control_mode,
            policy_version=ep.policy_version,
            verdict=l1.verdict,
            needs_deep_diagnosis=l1.needs_deep_diagnosis,
            level1_screening=l1,
            level2_provider="mock-l2",
            failure_window_sec=(4.2, 5.8),
            root_cause_category="specular_glare_grasp_slip",
            evidence={
                "visual": "상단 반사로 경계 오인식",
                "sensor": "t=4.6s 구간 effort 급락",
            },
        )


class MockHypothesisAggregator:
    def build_proposal(self, diagnoses: list[DiagnosisResult]) -> ActionProposal:
        first = diagnoses[0]
        sites = sorted({d.site_id for d in diagnoses})
        zones = sorted({d.zone_id for d in diagnoses})
        root_cause = first.root_cause_category or "unknown"

        if first.control_mode == "rule_based":
            return ActionProposal(
                hypothesis_id="hyp_mock_rule",
                control_mode="rule_based",
                target_site_ids=sites,
                target_zone_ids=zones,
                target_policy_version=first.policy_version,
                evidence_episodes=len(diagnoses),
                target_root_cause=root_cause,
                rule_tuning={"slowdown_distance_m": "1.2 -> 1.8"},
            )
        return ActionProposal(
            hypothesis_id="hyp_mock_vla",
            control_mode=first.control_mode,
            target_site_ids=sites,
            target_zone_ids=zones,
            target_policy_version=first.policy_version,
            evidence_episodes=len(diagnoses),
            target_root_cause=root_cause,
            sim_augmentation={
                "recommended_episodes": 500,
                "lighting_intensity": [1.5, 3.0],
            },
        )
