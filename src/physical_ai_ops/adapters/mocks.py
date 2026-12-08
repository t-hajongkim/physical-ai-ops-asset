from __future__ import annotations

import json
from typing import Any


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
        self._queue: list[dict[str, Any]] = []

    def publish(self, event: dict[str, Any]) -> None:
        self._queue.append(event)

    def consume(self) -> list[dict[str, Any]]:
        events = list(self._queue)
        self._queue.clear()
        return events


class MockDataParser:
    def can_parse(self, source_format: str) -> bool:
        return True

    def parse(self, raw_bytes: bytes, event: dict[str, Any]) -> dict[str, Any]:
        is_fail = "fail" in event["episode_id"]
        return {
            "episode_id": event["episode_id"],
            "robot_type": event["robot_type"],
            "control_mode": event["control_mode"],
            "raw_size": len(raw_bytes),
            "keyframes": [b"frame_0", b"frame_mid", b"frame_end"],
            "signals": {"effort": [0.8, 0.7, 0.1] if is_fail else [0.8, 0.8, 0.8]},
            "metadata": event.get("metadata", {}),
        }


class PassThroughSync:
    def validate(self, episode: dict[str, Any]) -> dict[str, Any]:
        is_fail = "fail" in episode["episode_id"]
        return {
            **episode,
            "sync_report": {
                "status": "WARN_CORRECTED" if is_fail else "OK",
                "clock_skew_ms": 52.0 if is_fail else 0.0,
                "resampled_target_hz": 30.0,
            },
        }


class MockDiagnostics:
    def screen_level1(self, synced: dict[str, Any]) -> dict[str, Any]:
        if "fail" in synced["episode_id"]:
            return {
                "episode_id": synced["episode_id"],
                "model": "mock-l1",
                "verdict": "INEFFICIENT_PASS",
                "needs_deep_diagnosis": True,
            }
        return {
            "episode_id": synced["episode_id"],
            "model": "mock-l1",
            "verdict": "PASS",
            "needs_deep_diagnosis": False,
        }

    def diagnose_level2(
        self, synced: dict[str, Any], l1: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "episode_id": synced["episode_id"],
            "robot_type": synced["robot_type"],
            "control_mode": synced["control_mode"],
            "level1_screening": l1,
            "level2_provider": "mock-l2",
            "failure_window_sec": [4.2, 5.8],
            "root_cause_category": "specular_glare_grasp_slip",
            "evidence": {
                "visual": "상단 반사로 경계 오인식",
                "sensor": "t=4.6s 구간 effort 급락",
            },
        }


class MockHypothesisAggregator:
    def build_proposal(self, diagnoses: list[dict[str, Any]]) -> dict[str, Any]:
        mode = diagnoses[0]["control_mode"] if diagnoses else "vla"
        if mode == "rule_based":
            return {
                "hypothesis_id": "hyp_mock_rule",
                "control_mode": "rule_based",
                "evidence_episodes": len(diagnoses),
                "rule_tuning": {"slowdown_distance_m": "1.2 -> 1.8"},
            }
        return {
            "hypothesis_id": "hyp_mock_vla",
            "control_mode": mode,
            "evidence_episodes": len(diagnoses),
            "sim_augmentation": {
                "recommended_episodes": 500,
                "lighting_intensity": [1.5, 3.0],
            },
        }
