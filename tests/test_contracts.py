from datetime import UTC, datetime

from schemas.models import (
    DiagnosisEvidence,
    DiagnosisRecord,
    DomainRandomization,
    LightingRandomization,
    MaterialRandomization,
    ScenarioConfig,
    ScreeningResult,
    SyncReport,
    TelemetryEvent,
)


def test_data_contracts_roundtrip() -> None:
    event = TelemetryEvent(
        episode_id="ep_0001",
        robot_id="aloha-cell-03",
        task_name="pick_vinyl_pack",
        recorded_at_utc=datetime.now(UTC),
        camera_hz=30.0,
        sensor_hz=100.0,
        raw_blob_uri="datasets/raw/aloha-cell-03/2026-12-08/ep_0001.hdf5",
    )
    assert event.camera_hz == 30.0

    report = SyncReport(
        episode_id=event.episode_id,
        status="WARN_CORRECTED",
        clock_skew_ms=48.2,
        skew_corrected=True,
        resampled_target_hz=30.0,
        dropped_frames=1,
        missing_action_steps=5,
        synced_parquet_uri="datasets/converted/aloha-cell-03/ep_0001_synced.parquet",
    )
    assert report.skew_corrected is True

    l1 = ScreeningResult(
        episode_id=event.episode_id,
        model="gpt-6.2-sol",
        verdict="ANOMALY",
        score=0.93,
        needs_deep_diagnosis=True,
    )
    diag = DiagnosisRecord(
        episode_id=event.episode_id,
        level1_screening=l1,
        level2_provider="azure-foundry-gpt-6.2-astra",
        failed=True,
        failure_window_sec=(4.2, 5.8),
        root_cause_category="specular_glare_grasp_slip",
        evidence=DiagnosisEvidence(visual="glare on vinyl", sensor="torque drop at 4.6s"),
        confidence=0.91,
    )
    assert diag.level1_screening.needs_deep_diagnosis is True

    cfg = ScenarioConfig(
        hypothesis_id="hyp_0001",
        priority="HIGH",
        evidence_episodes=12,
        target_task="pick_vinyl_pack",
        base_scene_usd="factory_cell3.usd",
        recommended_episodes=500,
        domain_randomization=DomainRandomization(
            lighting=LightingRandomization(intensity_range=(1.5, 3.0), angle_deg=(15.0, 60.0)),
            material=MaterialRandomization(packaging="glossy_vinyl", roughness_range=(0.05, 0.15)),
        ),
    )
    assert cfg.recommended_episodes == 500
