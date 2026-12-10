from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest
from fastapi.testclient import TestClient

from physical_ai_ops.adapters.event_azure_hubs import AzureEventHubsBus
from physical_ai_ops.adapters.mocks import MockDiagnostics, MockHypothesisAggregator
from physical_ai_ops.adapters.parser_hdf5 import GenericHdf5Parser
from physical_ai_ops.adapters.storage_azure_blob import AzureBlobStorage
from physical_ai_ops.adapters.storage_local import LocalDiskStorage
from physical_ai_ops.dashboard.app import create_app
from physical_ai_ops.edge_replay.local_replay import chunk_paths_by_sizes, replay_in_batches
from physical_ai_ops.pipeline.runner import PipelineService
from physical_ai_ops.schemas.models import IngestEvent
from physical_ai_ops.sync_validator.scipy_sync import ScipySyncValidator


class _FakeDownloader:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def readall(self) -> bytes:
        return self._payload


class _FakeBlobClient:
    def __init__(self, store: dict[str, bytes], name: str) -> None:
        self._store = store
        self._name = name

    def upload_blob(self, data: bytes, overwrite: bool = True) -> None:
        if not overwrite and self._name in self._store:
            raise FileExistsError(self._name)
        self._store[self._name] = bytes(data)

    def download_blob(self) -> _FakeDownloader:
        return _FakeDownloader(self._store[self._name])


class _FakeContainerClient:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def get_blob_client(self, blob_name: str) -> _FakeBlobClient:
        return _FakeBlobClient(self.blobs, blob_name)


class _FakeEventBatch:
    def __init__(self, max_items: int = 100) -> None:
        self.items: list[Any] = []
        self._max_items = max_items

    def add(self, item: Any) -> None:
        if len(self.items) >= self._max_items:
            raise ValueError("Batch is full")
        self.items.append(item)

    def __len__(self) -> int:
        return len(self.items)


class _FakePartitionContext:
    def __init__(self) -> None:
        self.checkpointed: list[Any] = []

    def update_checkpoint(self, event: Any) -> None:
        self.checkpointed.append(event)


class _FakeEventHubBroker:
    def __init__(self, max_batch_items: int = 100) -> None:
        self.queue: list[Any] = []
        self._max_batch_items = max_batch_items
        self.partition_context = _FakePartitionContext()

    def create_batch(self) -> _FakeEventBatch:
        return _FakeEventBatch(max_items=self._max_batch_items)

    def send_batch(self, batch: _FakeEventBatch) -> None:
        self.queue.extend(batch.items)

    def receive_batch(
        self,
        on_event_batch: Any,
        max_batch_size: int = 64,
        max_wait_time: float = 5.0,
        starting_position: str = "-1",
    ) -> None:
        out = self.queue[:max_batch_size]
        self.queue = self.queue[max_batch_size:]
        on_event_batch(self.partition_context, out)


def _make_sample_hdf5(path: Path, steps: int = 30) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as f:
        f.attrs["sim"] = False
        qpos = np.linspace(0.0, 1.0, steps * 14, dtype=np.float32).reshape(steps, 14)
        effort = np.full((steps, 14), 2.5, dtype=np.float32)
        f.create_dataset("action", data=qpos + 0.05)
        obs = f.create_group("observations")
        obs.create_dataset("qpos", data=qpos)
        obs.create_dataset("effort", data=effort)
        imgs = obs.create_group("images")
        frames = np.asarray([b"\xff\xd8fakejpeg\xff\xd9"] * steps, dtype="S32")
        imgs.create_dataset("cam_high", data=frames)
    return path


def test_azure_blob_storage_roundtrip_and_path_guard() -> None:
    fake_container = _FakeContainerClient()
    storage = AzureBlobStorage(container_client=fake_container, prefix="staging")

    storage.upload_raw("datasets/raw/ep1.bin", b"hello")
    assert storage.read_bytes("datasets/raw/ep1.bin") == b"hello"
    assert "staging/datasets/raw/ep1.bin" in fake_container.blobs

    storage.save_json("artifacts/diag.json", {"verdict": "FAIL", "note": "파지 실패"})
    parsed = json.loads(storage.read_bytes("artifacts/diag.json").decode("utf-8"))
    assert parsed["note"] == "파지 실패"

    storage.save_yaml("artifacts/proposal.yaml", {"hypothesis_id": "hyp-001"})
    assert b"hypothesis_id: hyp-001" in storage.read_bytes("artifacts/proposal.yaml")

    with pytest.raises(ValueError):
        storage.upload_raw("../escape.bin", b"nope")


def test_azure_event_hubs_serialize_deserialize_and_e2e_pipeline(tmp_path: Path) -> None:
    fake_container = _FakeContainerClient()
    broker = _FakeEventHubBroker(max_batch_items=1)
    storage = AzureBlobStorage(container_client=fake_container)
    bus = AzureEventHubsBus(producer_client=broker, consumer_client=broker)

    sample = _make_sample_hdf5(tmp_path / "cut_sausage" / "episode_0.hdf5")
    blob_uri = "datasets/raw/robot-01/cut_sausage__episode_0.hdf5"
    storage.upload_raw(blob_uri, sample.read_bytes())

    ev = IngestEvent(
        episode_id="cut_sausage__fail_0",
        robot_id="robot-01",
        site_id="pyeongtaek_fab1",
        zone_id="aloha_bench01",
        robot_type="arm",
        robot_model="aloha_vx300s",
        control_mode="vla",
        policy_version="vla_v1.2.0",
        source_format="hdf5",
        origin="real",
        blob_uri=blob_uri,
        metadata={"task_name": "cut_sausage"},
    )
    bus.publish(ev)

    service = PipelineService(
        storage=storage,
        event_bus=bus,
        parser=GenericHdf5Parser.from_yaml(Path("configs/datasets/vifailback.yaml")),
        sync=ScipySyncValidator(),
        diagnoser=MockDiagnostics(),
        hypothesis=MockHypothesisAggregator(),
    )
    proposal = service.run()
    assert proposal is not None
    assert "datasets/reports/cut_sausage__fail_0_diag.json" in fake_container.blobs
    assert "datasets/reports/action_proposal.yaml" in fake_container.blobs


def test_replay_in_batches_streams_10_10_10_2_10_10_with_30s_intervals(tmp_path: Path) -> None:
    paths = [
        _make_sample_hdf5(tmp_path / "task_a" / f"episode_{i}.hdf5", steps=10)
        for i in range(52)
    ]
    batch_sizes = [10, 10, 10, 2, 10, 10]
    chunks = chunk_paths_by_sizes(paths, batch_sizes)
    assert [len(c) for c in chunks] == batch_sizes

    fake_container = _FakeContainerClient()
    broker = _FakeEventHubBroker()
    storage = AzureBlobStorage(container_client=fake_container)
    bus = AzureEventHubsBus(producer_client=broker, consumer_client=broker)

    sleeps: list[float] = []
    batch_events_seen: list[int] = []

    counts = replay_in_batches(
        paths,
        storage=storage,
        event_bus=bus,
        batch_sizes=batch_sizes,
        interval_sec=30.0,
        on_batch_published=lambda idx, batch: (batch_events_seen.append(len(bus.consume())), None)[1],
        sleep_fn=sleeps.append,
    )

    assert counts == [10, 10, 10, 2, 10, 10]
    assert batch_events_seen == [10, 10, 10, 2, 10, 10]
    assert sleeps == [30.0, 30.0, 30.0, 30.0, 30.0]


def test_dashboard_app_serves_summary_episode_proposal_and_video(tmp_path: Path) -> None:
    store_dir = tmp_path / "store"
    videos_dir = tmp_path / "videos"
    videos_dir.mkdir(parents=True)
    (videos_dir / "ep_01.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

    storage = LocalDiskStorage(store_dir)
    storage.save_json(
        "artifacts/diagnostics/ep_01_l1.json",
        {"episode_id": "ep_01", "verdict": "FAIL", "needs_deep_diagnosis": True},
    )
    storage.save_json(
        "artifacts/diagnostics/ep_01_diag.json",
        {
            "episode_id": "ep_01",
            "verdict": "FAIL",
            "root_cause": "near_miss_grasp",
            "failure_window_sec": [2.0, 4.5],
            "evidence": {"summary": "파지 실패"},
        },
    )
    storage.save_yaml(
        "artifacts/proposals/action_proposal.yaml",
        {"hypothesis_id": "hyp-001", "control_mode": "vla"},
    )

    client = TestClient(create_app(store_dir=store_dir, videos_dir=videos_dir))
    assert client.get("/api/health").status_code == 200
    assert "Physical AI Ops Live Dashboard" in client.get("/").text

    summary = client.get("/api/summary").json()
    assert summary["total"] == 1
    assert summary["verdicts"] == {"FAIL": 1}
    assert summary["root_causes"] == {"near_miss_grasp": 1}

    ep = client.get("/api/episodes/ep_01").json()
    assert ep["root_cause"] == "near_miss_grasp"

    proposal = client.get("/api/proposal").json()
    assert proposal["hypothesis_id"] == "hyp-001"

    vid = client.get("/api/videos/ep_01.mp4")
    assert vid.status_code == 200
    assert vid.headers["content-type"] == "video/mp4"
