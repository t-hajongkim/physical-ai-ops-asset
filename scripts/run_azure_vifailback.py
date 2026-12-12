from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import h5py
from huggingface_hub import hf_hub_download

from physical_ai_ops.adapters.diagnostics_anthropic import AnthropicDiagnostics
from physical_ai_ops.adapters.event_azure_hubs import AzureEventHubsBus
from physical_ai_ops.adapters.mocks import MockDiagnostics, MockHypothesisAggregator
from physical_ai_ops.adapters.parser_hdf5 import GenericHdf5Parser
from physical_ai_ops.adapters.storage_azure_blob import AzureBlobStorage
from physical_ai_ops.core.ports import DiagnosticsPort, HypothesisPort
from physical_ai_ops.hypothesis.aggregator import RuleBasedHypothesisAggregator
from physical_ai_ops.schemas.models import DiagnosisResult, IngestEvent
from physical_ai_ops.sync_validator.scipy_sync import ScipySyncValidator

from download_vifailback_sample import REPO_ID, SAMPLE_52_FILES


def _parse_batch_sizes(raw: str) -> list[int]:
    sizes = [int(part.strip()) for part in raw.split(",") if part.strip()]
    if not sizes or any(s <= 0 for s in sizes):
        raise ValueError("batch-sizes must contain positive integers")
    return sizes


def _chunk_by_sizes(items: list[str], batch_sizes: list[int]) -> list[list[str]]:
    batches: list[list[str]] = []
    cursor = 0
    idx = 0
    while cursor < len(items):
        size = batch_sizes[idx] if idx < len(batch_sizes) else batch_sizes[-1]
        batches.append(items[cursor : cursor + size])
        cursor += size
        idx += 1
    return batches


def _extract_mp4_bytes(h5_path: Path, fps: int = 30) -> bytes:
    with h5py.File(h5_path, "r") as f:
        frames = f["observations/images/cam_high"][:]
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for idx, raw in enumerate(frames):
            (tmp_dir / f"{idx:05d}.jpg").write_bytes(bytes(raw))
        mp4_path = tmp_dir / "episode.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-framerate",
                str(fps),
                "-i",
                str(tmp_dir / "%05d.jpg"),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(mp4_path),
            ],
            check=True,
        )
        return mp4_path.read_bytes()


def upload_keyframes(
    storage: AzureBlobStorage,
    episode_id: str,
    keyframes: list[bytes],
    timestamps_sec: list[float] | None,
    max_frames: int = 8,
) -> int:
    if not keyframes:
        return 0
    total = len(keyframes)
    if total <= max_frames:
        indices = list(range(total))
    else:
        indices = sorted({round(i * (total - 1) / (max_frames - 1)) for i in range(max_frames)})

    for out_idx, frame_idx in enumerate(indices):
        ts = (
            float(timestamps_sec[frame_idx])
            if timestamps_sec and frame_idx < len(timestamps_sec)
            else float(frame_idx) * 0.5
        )
        blob_path = f"frames/{episode_id}/frame_{out_idx:02d}_{ts:.2f}s.jpg"
        storage.upload_raw(blob_path, keyframes[frame_idx])
    return len(indices)


def _delete_prefixes(storage: AzureBlobStorage, prefixes: tuple[str, ...]) -> int:
    deleted = 0
    container = storage.container_client
    for prefix in prefixes:
        for item in list(container.list_blobs(name_starts_with=prefix)):
            blob_name = getattr(item, "name", str(item))
            container.get_blob_client(blob_name).delete_blob()
            deleted += 1
    return deleted


def _load_existing_reports(
    storage: AzureBlobStorage,
) -> tuple[set[str], list[DiagnosisResult]]:
    done_ids: set[str] = set()
    diagnoses: list[DiagnosisResult] = []
    container = storage.container_client
    for item in list(container.list_blobs(name_starts_with="datasets/reports/")):
        blob_name = getattr(item, "name", str(item))
        if blob_name.endswith("_l1.json"):
            ep_id = blob_name.rsplit("/", 1)[-1].removesuffix("_l1.json")
            done_ids.add(ep_id)
        elif blob_name.endswith("_diag.json"):
            raw = container.get_blob_client(blob_name).download_blob().readall()
            diagnoses.append(DiagnosisResult.model_validate(json.loads(raw.decode("utf-8"))))
    return done_ids, diagnoses


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch-limit", type=int, default=0)
    parser.add_argument("--batch-sizes", default="10,10,10,2,10,10")
    parser.add_argument("--interval-sec", type=float, default=30.0)
    parser.add_argument("--skip-existing", action="store_true")
    parser.add_argument("--reset-all", action="store_true")
    parser.add_argument("--diagnostics", choices=["opus", "mock"], default="opus")
    parser.add_argument("--use-eventhub", action="store_true")
    parser.add_argument("--publish-only", action="store_true")
    parser.add_argument("--profile", type=Path, default=Path("configs/datasets/vifailback.yaml"))
    parser.add_argument("--model-config", type=Path, default=Path("configs/models/opus_5_5.yaml"))
    parser.add_argument("--prescription-config", type=Path, default=Path("configs/prescriptions/arm.yaml"))
    parser.add_argument("--robot-id", default="robot-01")
    parser.add_argument("--site-id", default="pyeongtaek_fab1")
    parser.add_argument("--zone-id", default="aloha_bench01")
    parser.add_argument("--policy-version", default="vla_v1.2.0")
    args = parser.parse_args()

    storage = AzureBlobStorage.from_env()
    event_bus = AzureEventHubsBus.from_env() if (args.use_eventhub or args.publish_only) else None

    if args.reset_all:
        removed = _delete_prefixes(storage, ("datasets/reports/", "frames/", "videos/"))
        print(f"[RESET] deleted {removed} blobs")

    done_ids: set[str] = set()
    diagnoses: list[DiagnosisResult] = []
    if args.skip_existing:
        done_ids, diagnoses = _load_existing_reports(storage)
        print(f"[RESUME] existing={len(done_ids)}, diagnoses={len(diagnoses)}")

    all_targets = SAMPLE_52_FILES[: args.limit] if args.limit > 0 else list(SAMPLE_52_FILES)
    pending: list[str] = []
    for remote_path in all_targets:
        _, task_name, filename = remote_path.split("/")
        ep_id = f"{task_name}__{Path(filename).stem}"
        if ep_id not in done_ids:
            pending.append(remote_path)

    batches = _chunk_by_sizes(pending, _parse_batch_sizes(args.batch_sizes))
    if args.batch_limit > 0:
        batches = batches[: args.batch_limit]

    parser_adapter = GenericHdf5Parser.from_yaml(args.profile)
    sync_validator = ScipySyncValidator()
    diagnoser: DiagnosticsPort | None = None
    hypothesis: HypothesisPort | None = None
    if not args.publish_only:
        if args.diagnostics == "opus":
            diagnoser = AnthropicDiagnostics.from_yaml(args.model_config)
            hypothesis = RuleBasedHypothesisAggregator.from_yaml(args.prescription_config)
        else:
            diagnoser = MockDiagnostics()
            hypothesis = MockHypothesisAggregator()

    for b_idx, batch in enumerate(batches, start=1):
        print(f"[BATCH {b_idx}/{len(batches)}] size={len(batch)}")
        for remote_path in batch:
            _, task_name, filename = remote_path.split("/")
            ep_id = f"{task_name}__{Path(filename).stem}"
            cached = Path(
                hf_hub_download(repo_id=REPO_ID, repo_type="dataset", filename=remote_path)
            )
            try:
                raw_bytes = cached.read_bytes()
                blob_uri = f"datasets/raw/{args.robot_id}/{ep_id}.hdf5"
                storage.upload_raw(blob_uri, raw_bytes)
                storage.upload_raw(f"videos/{ep_id}.mp4", _extract_mp4_bytes(cached))

                event = IngestEvent(
                    episode_id=ep_id,
                    robot_id=args.robot_id,
                    site_id=args.site_id,
                    zone_id=args.zone_id,
                    robot_type="arm",
                    robot_model="aloha_vx300s",
                    control_mode="vla",
                    policy_version=args.policy_version,
                    source_format="hdf5",
                    origin="real",
                    blob_uri=blob_uri,
                    metadata={"task_name": task_name, "remote_path": remote_path},
                )
                if event_bus is not None:
                    event_bus.publish(event)

                if args.publish_only or diagnoser is None or hypothesis is None:
                    print(f"  [PUBLISHED] {ep_id}")
                    continue

                episode = parser_adapter.parse(raw_bytes, event)
                synced = sync_validator.validate(episode)
                upload_keyframes(
                    storage,
                    ep_id,
                    synced.episode.keyframes,
                    synced.episode.metadata.get("keyframe_timestamps_sec"),
                )

                l1 = diagnoser.screen_level1(synced)
                storage.save_json(f"datasets/reports/{ep_id}_l1.json", l1.model_dump(mode="json"))
                if l1.verdict != "PASS":
                    diag = diagnoser.diagnose_level2(synced, l1)
                    storage.save_json(
                        f"datasets/reports/{ep_id}_diag.json",
                        diag.model_dump(mode="json"),
                    )
                    diagnoses.append(diag)
                    proposal = hypothesis.build_proposal(diagnoses)
                    storage.save_yaml(
                        "datasets/reports/action_proposal.yaml",
                        proposal.model_dump(mode="json"),
                    )
                print(f"  [DONE] {ep_id} -> {l1.verdict}")
            finally:
                if cached.exists():
                    try:
                        cached.unlink()
                    except OSError:
                        pass

        if b_idx < len(batches) and args.interval_sec > 0:
            time.sleep(args.interval_sec)


if __name__ == "__main__":
    main()
