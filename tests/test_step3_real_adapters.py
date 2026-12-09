from __future__ import annotations

import io
from pathlib import Path

import h5py
import numpy as np
import pytest
import yaml

from physical_ai_ops.adapters.mocks import (
    InMemoryEventBus,
    MockDiagnostics,
    MockHypothesisAggregator,
)
from physical_ai_ops.adapters.parser_hdf5 import GenericHdf5Parser
from physical_ai_ops.adapters.storage_local import LocalDiskStorage
from physical_ai_ops.edge_replay.local_replay import replay_local_files
from physical_ai_ops.pipeline.runner import PipelineService
from physical_ai_ops.schemas.models import IngestEvent
from physical_ai_ops.sync_validator.scipy_sync import ScipySyncValidator

VIFAILBACK_PROFILE = Path("configs/datasets/vifailback.yaml")


def _build_hdf5_bytes(
    num_steps: int = 30,
    timestamps: np.ndarray | None = None,
    camera_timestamps: np.ndarray | None = None,
    include_images: bool = True,
) -> bytes:
    buf = io.BytesIO()
    with h5py.File(buf, "w") as f:
        f.attrs["sim"] = False
        qpos = np.linspace(0.0, 1.0, num_steps * 14, dtype=np.float32).reshape(num_steps, 14)
        effort = np.full((num_steps, 14), 2.5, dtype=np.float32)
        action = qpos + 0.05
        f.create_dataset("observations/qpos", data=qpos)
        f.create_dataset("observations/effort", data=effort)
        f.create_dataset("action", data=action)
        if timestamps is not None:
            f.create_dataset("timestamps", data=timestamps)
        if camera_timestamps is not None:
            f.create_dataset("camera_timestamps", data=camera_timestamps)
        if include_images:
            frames = np.asarray([b"\xff\xd8fakejpeg\xff\xd9"] * num_steps, dtype="S32")
            f.create_dataset("observations/images/cam_high", data=frames)
    return buf.getvalue()


def test_local_disk_storage_roundtrip_and_guard(tmp_path: Path) -> None:
    storage = LocalDiskStorage(tmp_path / "store")
    storage.upload_raw("datasets/raw/ep1.hdf5", b"binary-payload")
    assert storage.read_bytes("datasets/raw/ep1.hdf5") == b"binary-payload"

    storage.save_json("datasets/reports/ep1_diag.json", {"verdict": "FAIL"})
    storage.save_yaml("datasets/reports/action_proposal.yaml", {"control_mode": "vla"})

    yaml_text = (tmp_path / "store/datasets/reports/action_proposal.yaml").read_text(encoding="utf-8")
    assert yaml.safe_load(yaml_text) == {"control_mode": "vla"}

    with pytest.raises(ValueError):
        storage.upload_raw("../escape.txt", b"bad")


def test_vifailback_parser_extracts_signals_and_keyframes() -> None:
    raw = _build_hdf5_bytes(num_steps=30, include_images=True)
    event = IngestEvent(
        episode_id="cut_sausage__ep0",
        robot_id="aloha-01",
        site_id="pyeongtaek_fab1",
        zone_id="aloha_bench01",
        robot_type="arm",
        control_mode="vla",
        policy_version="vla_v1.2.0",
        source_format="hdf5",
        blob_uri="datasets/raw/aloha-01/ep0.hdf5",
    )

    parser = GenericHdf5Parser.from_yaml(VIFAILBACK_PROFILE)
    assert parser.can_parse("hdf5") is True
    assert parser.can_parse("jsonl") is False

    ep = parser.parse(raw, event)
    assert len(ep.timestamps_sec) == 30
    assert len(ep.keyframes) == 3
    assert ep.metadata["keyframe_timestamps_sec"] == [0.0, 0.5, 0.967]
    assert ep.keyframes[0] == b"\xff\xd8fakejpeg\xff\xd9"
    assert set(ep.signals.keys()) >= {
        "qpos_l2_norm",
        "effort_abs_max",
        "gripper_0_pos",
        "gripper_1_pos",
        "action_delta_norm",
    }
    assert ep.site_id == "pyeongtaek_fab1"
    assert ep.metadata["dataset_profile"] == "vifailback"
    assert ep.metadata["num_joints"] == 14


def test_generic_hdf5_parser_switches_dataset_via_yaml_only(tmp_path: Path) -> None:
    custom_yaml = tmp_path / "customer_b.yaml"
    custom_yaml.write_text(
        yaml.safe_dump(
            {
                "dataset_name": "customer_b_franka",
                "default_hz": 50.0,
                "num_keyframes": 2,
                "qpos_key": "robot/joint_positions",
                "effort_key": "robot/joint_torques",
                "action_key": "robot/cmd",
                "camera_key": "sensors/rgb_top",
                "images_group_key": "sensors",
                "gripper_indices": [7],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    buf = io.BytesIO()
    with h5py.File(buf, "w") as f:
        qpos = np.ones((20, 8), dtype=np.float32)
        f.create_dataset("robot/joint_positions", data=qpos)
        f.create_dataset("robot/joint_torques", data=np.full((20, 8), 1.5, dtype=np.float32))
        f.create_dataset("robot/cmd", data=qpos + 0.1)
        f.create_dataset("sensors/rgb_top", data=np.asarray([b"jpeg"] * 20, dtype="S16"))

    event = IngestEvent(
        episode_id="franka_pick_01",
        robot_id="franka-02",
        robot_type="arm",
        control_mode="vla",
        source_format="hdf5",
        blob_uri="datasets/raw/franka-02/ep01.hdf5",
    )

    parser = GenericHdf5Parser.from_yaml(custom_yaml)
    ep = parser.parse(buf.getvalue(), event)
    assert ep.metadata["dataset_profile"] == "customer_b_franka"
    assert ep.metadata["source_hz"] == 50.0
    assert ep.metadata["num_joints"] == 8
    assert len(ep.keyframes) == 2
    assert "gripper_0_pos" in ep.signals
    assert "gripper_1_pos" not in ep.signals


def test_scipy_sync_validator_ok_warn_and_failed() -> None:
    parser = GenericHdf5Parser.from_yaml(VIFAILBACK_PROFILE)
    validator = ScipySyncValidator(target_hz=30.0, ok_threshold_ms=15.0, max_skew_ms=50.0)

    def make_event(ep_id: str) -> IngestEvent:
        return IngestEvent(
            episode_id=ep_id,
            robot_id="aloha-01",
            robot_type="arm",
            control_mode="vla",
            source_format="hdf5",
            blob_uri=f"datasets/raw/{ep_id}.hdf5",
        )

    base_ts = np.arange(30, dtype=np.float64) / 30.0

    ep_ok = parser.parse(_build_hdf5_bytes(30, timestamps=base_ts), make_event("ep_ok"))
    res_ok = validator.validate(ep_ok)
    assert res_ok.sync_report.status == "OK"
    assert res_ok.sync_report.clock_skew_ms <= 15.0

    warn_cam_ts = base_ts + 0.030
    ep_warn = parser.parse(
        _build_hdf5_bytes(30, timestamps=base_ts, camera_timestamps=warn_cam_ts),
        make_event("ep_warn"),
    )
    res_warn = validator.validate(ep_warn)
    assert res_warn.sync_report.status == "WARN_CORRECTED"
    assert 15.0 < res_warn.sync_report.clock_skew_ms <= 50.0
    assert len(res_warn.episode.signals["qpos_l2_norm"]) == len(res_warn.episode.timestamps_sec)

    fail_cam_ts = base_ts + 0.080
    ep_fail = parser.parse(
        _build_hdf5_bytes(30, timestamps=base_ts, camera_timestamps=fail_cam_ts),
        make_event("ep_fail"),
    )
    res_fail = validator.validate(ep_fail)
    assert res_fail.sync_report.status == "FAILED"
    assert res_fail.sync_report.clock_skew_ms > 50.0


def test_step3_pipeline_end_to_end_on_disk(tmp_path: Path) -> None:
    sample_dir = tmp_path / "cut_sausage"
    sample_dir.mkdir()

    base_ts = np.arange(30, dtype=np.float64) / 30.0
    ep_fail_path = sample_dir / "ep_fail_01.hdf5"
    ep_fail_path.write_bytes(_build_hdf5_bytes(30, timestamps=base_ts))

    ep_bad_sync_path = sample_dir / "ep_fail_bad_sync.hdf5"
    ep_bad_sync_path.write_bytes(
        _build_hdf5_bytes(30, timestamps=base_ts, camera_timestamps=base_ts + 0.090)
    )

    store_dir = tmp_path / "local_store"
    storage = LocalDiskStorage(store_dir)
    event_bus = InMemoryEventBus()

    replayed = replay_local_files(
        [ep_fail_path, ep_bad_sync_path],
        storage=storage,
        event_bus=event_bus,
    )
    assert replayed == 2

    service = PipelineService(
        storage=storage,
        event_bus=event_bus,
        parser=GenericHdf5Parser.from_yaml(VIFAILBACK_PROFILE),
        sync=ScipySyncValidator(),
        diagnoser=MockDiagnostics(),
        hypothesis=MockHypothesisAggregator(),
    )
    proposal = service.run()

    assert proposal is not None
    assert proposal.evidence_episodes == 1
    assert (store_dir / "datasets/reports/cut_sausage__ep_fail_01_diag.json").exists()
    assert not (store_dir / "datasets/reports/cut_sausage__ep_fail_bad_sync_diag.json").exists()
    assert (store_dir / "datasets/reports/action_proposal.yaml").exists()
