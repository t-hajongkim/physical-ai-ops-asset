from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest

from physical_ai_ops.adapters.diagnostics_anthropic import (
    AnthropicDiagnostics,
    _extract_json_object,
)
from physical_ai_ops.adapters.mocks import InMemoryEventBus
from physical_ai_ops.adapters.parser_hdf5 import GenericHdf5Parser
from physical_ai_ops.adapters.storage_local import LocalDiskStorage
from physical_ai_ops.edge_replay.local_replay import replay_local_files
from physical_ai_ops.hypothesis.aggregator import RuleBasedHypothesisAggregator
from physical_ai_ops.pipeline.runner import PipelineService
from physical_ai_ops.schemas.models import (
    DiagnosisResult,
    IngestEvent,
    Level1Screening,
    SyncedEpisode,
    SyncReport,
    UnifiedEpisode,
)
from physical_ai_ops.sync_validator.scipy_sync import ScipySyncValidator

MODEL_CONFIG_PATH = Path("configs/models/opus_5_5.yaml")
VIFAILBACK_PROFILE = Path("configs/datasets/vifailback.yaml")
ARM_PRESCRIPTION_PATH = Path("configs/prescriptions/arm.yaml")
AMR_PRESCRIPTION_PATH = Path("configs/prescriptions/amr.yaml")


@dataclass
class _FakeTextBlock:
    text: str
    type: str = "text"


@dataclass
class _FakeResponse:
    content: list[_FakeTextBlock]


class _FakeMessagesAPI:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> _FakeResponse:
        self.calls.append(kwargs)
        if not self._responses:
            raise AssertionError("Unexpected extra LLM call")
        return _FakeResponse(content=[_FakeTextBlock(text=self._responses.pop(0))])


class _FakeAnthropicClient:
    def __init__(self, responses: list[str]) -> None:
        self.messages = _FakeMessagesAPI(responses)


def _make_synced_episode(
    episode_id: str = "ep_01",
    control_mode: str = "vla",
    num_frames: int = 5,
) -> SyncedEpisode:
    ep = UnifiedEpisode(
        episode_id=episode_id,
        robot_id="aloha-01",
        site_id="pyeongtaek_fab1",
        zone_id="bench01",
        robot_type="arm",
        control_mode=control_mode,
        policy_version="vla_v1.2.0",
        timestamps_sec=[0.0, 0.5, 1.0, 1.5, 2.0],
        keyframes=[b"\xff\xd8fake\xff\xd9"] * num_frames,
        signals={
            "effort_abs_max": [0.2, 0.3, 1.8, 0.4, 0.2],
            "action_delta_norm": [0.05, 0.06, 0.22, 0.08, 0.04],
        },
        metadata={
            "task_name": "cut_sausage",
            "keyframe_timestamps_sec": [0.0, 0.5, 1.0, 1.5, 2.0][:num_frames],
        },
    )
    return SyncedEpisode(
        episode=ep,
        sync_report=SyncReport(status="OK", clock_skew_ms=0.0, resampled_target_hz=30.0),
    )


def test_extract_json_object_handles_prose_and_code_fences() -> None:
    prose = '**Verdict: FAIL.** Here is the result:\n{"verdict": "FAIL", "needs_deep_diagnosis": true}'
    assert _extract_json_object(prose)["verdict"] == "FAIL"

    fenced = 'Analysis:\n```json\n{"verdict": "INEFFICIENT_PASS", "needs_deep_diagnosis": true}\n```'
    assert _extract_json_object(fenced)["verdict"] == "INEFFICIENT_PASS"

    with pytest.raises(ValueError):
        _extract_json_object("no json here")


def test_anthropic_diagnostics_l1_and_l2_with_mock_client() -> None:
    fake_client = _FakeAnthropicClient(
        [
            '**Screening complete.** {"verdict": "INEFFICIENT_PASS", "needs_deep_diagnosis": true, "reason": "near-miss grasp"}',
            '```json\n{"failure_window_sec": [1.0, 1.5], "root_cause_category": "near_miss_grasp", "evidence": {"visual": "gripper grazed edge at 1.0s", "sensor": "effort peaked at 1.8 at 1.0s", "summary": "Near-miss grasp recovered after retry"}}\n```',
        ]
    )
    diag_adapter = AnthropicDiagnostics.from_yaml(MODEL_CONFIG_PATH, client=fake_client)
    synced = _make_synced_episode()

    l1 = diag_adapter.screen_level1(synced)
    assert l1.verdict == "INEFFICIENT_PASS"
    assert l1.needs_deep_diagnosis is True
    assert l1.model == "claude-opus-5-5"
    assert fake_client.messages.calls[0]["max_tokens"] >= 2048

    l2 = diag_adapter.diagnose_level2(synced, l1)
    assert l2.root_cause_category == "near_miss_grasp"
    assert l2.failure_window_sec == (1.0, 1.5)
    assert l2.level2_provider == "anthropic:claude-opus-5-5"
    assert "visual" in l2.evidence
    assert len(fake_client.messages.calls) == 2


def test_hypothesis_aggregator_branches_vla_and_rule_based() -> None:
    aggregator = RuleBasedHypothesisAggregator.from_yaml(ARM_PRESCRIPTION_PATH)

    vla_diagnoses = [
        DiagnosisResult(
            episode_id="ep_1",
            site_id="site_a",
            zone_id="zone_1",
            robot_type="arm",
            control_mode="vla",
            policy_version="vla_v2.0",
            verdict="FAIL",
            needs_deep_diagnosis=True,
            failure_window_sec=(1.0, 2.0),
            root_cause_category="grasp_slip",
        ),
        DiagnosisResult(
            episode_id="ep_2",
            site_id="site_a",
            zone_id="zone_2",
            robot_type="arm",
            control_mode="vla",
            policy_version="vla_v2.0",
            verdict="INEFFICIENT_PASS",
            needs_deep_diagnosis=True,
            failure_window_sec=(3.0, 4.0),
            root_cause_category="grasp_slip",
        ),
    ]
    vla_proposal = aggregator.build_proposal(vla_diagnoses)
    assert vla_proposal.control_mode == "vla"
    assert vla_proposal.target_root_cause == "grasp_slip"
    assert vla_proposal.evidence_episodes == 2
    assert vla_proposal.sim_augmentation is not None
    assert vla_proposal.rule_tuning is None
    assert vla_proposal.sim_augmentation["verdict_breakdown"] == {
        "FAIL": 1,
        "INEFFICIENT_PASS": 1,
    }

    rule_diagnoses = [
        DiagnosisResult(
            episode_id="ep_3",
            site_id="site_b",
            zone_id="zone_9",
            robot_type="arm",
            control_mode="rule_based",
            policy_version="plc_v4.1",
            verdict="FAIL",
            needs_deep_diagnosis=True,
            failure_window_sec=(0.5, 1.0),
            root_cause_category="collision_spike",
        )
    ]
    rule_proposal = aggregator.build_proposal(rule_diagnoses)
    assert rule_proposal.control_mode == "rule_based"
    assert rule_proposal.rule_tuning is not None
    assert rule_proposal.sim_augmentation is None
    assert "contact_impedance_damping_scale" in rule_proposal.rule_tuning["parameter_adjustments"]


def test_hypothesis_aggregator_switches_domain_via_yaml_only() -> None:
    amr_aggregator = RuleBasedHypothesisAggregator.from_yaml(AMR_PRESCRIPTION_PATH)
    amr_diagnoses = [
        DiagnosisResult(
            episode_id="delivery_bot_07",
            site_id="gangnam_hub",
            zone_id="corridor_b",
            robot_type="amr",
            control_mode="rule_based",
            policy_version="nav2_v3.1",
            verdict="FAIL",
            needs_deep_diagnosis=True,
            failure_window_sec=(12.0, 18.5),
            root_cause_category="obstacle_deadlock",
        )
    ]
    proposal = amr_aggregator.build_proposal(amr_diagnoses)
    assert proposal.hypothesis_id == "hyp-amr-obstacle_deadlock-001"
    assert proposal.rule_tuning is not None
    assert proposal.rule_tuning["domain"] == "amr"
    assert proposal.rule_tuning["parameter_adjustments"]["recovery_backoff_dist_m"] == 0.6


def test_step4_full_pipeline_skips_l2_on_pass(tmp_path: Path) -> None:
    def _hdf5_bytes(num_steps: int = 30) -> bytes:
        buf = io.BytesIO()
        with h5py.File(buf, "w") as f:
            qpos = np.linspace(0.0, 1.0, num_steps * 14, dtype=np.float32).reshape(num_steps, 14)
            f.create_dataset("observations/qpos", data=qpos)
            f.create_dataset("observations/effort", data=np.full((num_steps, 14), 1.2, dtype=np.float32))
            f.create_dataset("action", data=qpos + 0.02)
            f.create_dataset("observations/images/cam_high", data=np.asarray([b"\xff\xd8jpg\xff\xd9"] * num_steps, dtype="S32"))
        return buf.getvalue()

    task_dir = tmp_path / "cut_sausage"
    task_dir.mkdir()
    ep_pass = task_dir / "ep_pass.hdf5"
    ep_fail = task_dir / "ep_fail.hdf5"
    ep_pass.write_bytes(_hdf5_bytes(30))
    ep_fail.write_bytes(_hdf5_bytes(30))

    fake_client = _FakeAnthropicClient(
        [
            json.dumps({"verdict": "PASS", "needs_deep_diagnosis": False, "reason": "clean"}),
            json.dumps({"verdict": "FAIL", "needs_deep_diagnosis": True, "reason": "dropped object"}),
            json.dumps(
                {
                    "failure_window_sec": [0.5, 0.95],
                    "root_cause_category": "grasp_slip",
                    "evidence": {"visual": "slipped at 0.5s", "sensor": "effort drop", "summary": "slip"},
                }
            ),
        ]
    )

    store_dir = tmp_path / "store"
    storage = LocalDiskStorage(store_dir)
    event_bus = InMemoryEventBus()
    replay_local_files([ep_pass, ep_fail], storage=storage, event_bus=event_bus)

    service = PipelineService(
        storage=storage,
        event_bus=event_bus,
        parser=GenericHdf5Parser.from_yaml(VIFAILBACK_PROFILE),
        sync=ScipySyncValidator(),
        diagnoser=AnthropicDiagnostics.from_yaml(MODEL_CONFIG_PATH, client=fake_client),
        hypothesis=RuleBasedHypothesisAggregator(),
    )
    proposal = service.run()

    assert proposal is not None
    assert proposal.evidence_episodes == 1
    assert proposal.target_root_cause == "grasp_slip"
    assert len(fake_client.messages.calls) == 3
    assert not (store_dir / "datasets/reports/cut_sausage__ep_pass_diag.json").exists()
    assert (store_dir / "datasets/reports/cut_sausage__ep_fail_diag.json").exists()
    assert (store_dir / "datasets/reports/action_proposal.yaml").exists()


def test_hypothesis_aggregator_builds_top3_data_advice_plan() -> None:
    aggregator = RuleBasedHypothesisAggregator.from_yaml(ARM_PRESCRIPTION_PATH)
    causes = [
        "grasp_slip",
        "grasp_slip",
        "grasp_slip",
        "near_miss_grasp",
        "near_miss_grasp",
        "collision_spike",
        "inefficient_trajectory",
    ]
    diagnoses = [
        DiagnosisResult(
            episode_id=f"ep_{i}",
            site_id="site_a",
            zone_id="zone_1",
            robot_type="arm",
            control_mode="vla",
            policy_version="vla_v2.0",
            verdict="FAIL",
            needs_deep_diagnosis=True,
            failure_window_sec=(1.0 + i, 2.0 + i),
            root_cause_category=cause,
        )
        for i, cause in enumerate(causes)
    ]

    proposal = aggregator.build_proposal(diagnoses)
    assert proposal.sim_augmentation is not None
    plan = proposal.sim_augmentation["data_advice_plan"]
    recs = plan["recommendations"]

    assert plan["total_diagnosed"] == 7
    assert plan["top_causes_covered"] == 3
    assert [r["priority"] for r in recs] == ["P1", "P2", "P3"]
    assert [r["root_cause"] for r in recs] == [
        "grasp_slip",
        "near_miss_grasp",
        "collision_spike",
    ]
    assert recs[0]["observed_count"] == 3
    assert recs[0]["share_pct"] == 42.9
    assert sum(recs[0]["dataset_mix"].values()) == 100
    assert len(recs[0]["required_modalities"]) >= 3
    assert len(recs[0]["collection_conditions"]) >= 3
    assert plan["total_recommended_real_episodes"] == 40 + 35 + 30
    assert plan["total_recommended_sim_episodes"] == 200 + 150 + 200
