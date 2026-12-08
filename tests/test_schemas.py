import pytest
from pydantic import ValidationError

from physical_ai_ops.schemas.models import (
    ActionProposal,
    DiagnosisResult,
    IngestEvent,
    SyncReport,
    UnifiedEpisode,
)


def test_ingest_event_accepts_full_context() -> None:
    event = IngestEvent(
        episode_id="ep_001",
        robot_id="arm-03",
        site_id="pyeongtaek_fab1",
        zone_id="lineA_station02",
        robot_type="arm",
        robot_model="franka_panda",
        control_mode="vla",
        policy_version="vla_v1.2.0",
        source_format="hdf5",
        origin="real",
        blob_uri="datasets/raw/pyeongtaek_fab1/arm-03/ep_001.hdf5",
    )
    assert event.schema_version == "1.0"
    assert event.site_id == "pyeongtaek_fab1"
    assert event.zone_id == "lineA_station02"
    assert event.policy_version == "vla_v1.2.0"


def test_ingest_event_rejects_invalid_fields() -> None:
    with pytest.raises(ValidationError):
        IngestEvent(
            episode_id="",
            robot_id="arm-03",
            robot_type="drone",
            control_mode="vla",
            source_format="hdf5",
            blob_uri="datasets/raw/ep.hdf5",
        )


def test_unified_episode_allows_empty_keyframes_for_log_only() -> None:
    ep = UnifiedEpisode(
        episode_id="ep_amr_01",
        robot_id="amr-12",
        site_id="incheon_dc2",
        zone_id="aisle_B04",
        robot_type="amr",
        control_mode="rule_based",
        policy_version="nav_rule_v2.4",
        timestamps_sec=[0.0, 1.0, 2.0],
        keyframes=[],
        signals={"linear_vel": [1.2, 1.0, 0.0]},
    )
    assert ep.keyframes == []


def test_sync_report_rejects_negative_skew_and_zero_hz() -> None:
    with pytest.raises(ValidationError):
        SyncReport(status="OK", clock_skew_ms=-1.0, resampled_target_hz=30.0)
    with pytest.raises(ValidationError):
        SyncReport(status="OK", clock_skew_ms=0.0, resampled_target_hz=0.0)


def test_diagnosis_result_rejects_inverted_window() -> None:
    with pytest.raises(ValidationError):
        DiagnosisResult(
            episode_id="ep_001",
            robot_type="arm",
            control_mode="vla",
            verdict="FAIL",
            needs_deep_diagnosis=True,
            failure_window_sec=(6.0, 4.0),
        )


def test_action_proposal_enforces_mode_payload() -> None:
    with pytest.raises(ValidationError):
        ActionProposal(
            hypothesis_id="hyp_1",
            control_mode="vla",
            evidence_episodes=1,
            target_root_cause="specular_glare_grasp_slip",
            sim_augmentation=None,
        )

    rule_prop = ActionProposal(
        hypothesis_id="hyp_2",
        control_mode="rule_based",
        target_site_ids=["incheon_dc2"],
        target_zone_ids=["aisle_B04"],
        target_policy_version="nav_rule_v2.4",
        evidence_episodes=3,
        target_root_cause="late_braking_threshold",
        rule_tuning={"slowdown_distance_m": "1.2 -> 1.8"},
    )
    assert rule_prop.rule_tuning is not None
