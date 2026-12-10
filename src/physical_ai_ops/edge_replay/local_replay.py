from __future__ import annotations

import argparse
import time
from collections.abc import Callable
from pathlib import Path

from physical_ai_ops.adapters.diagnostics_anthropic import AnthropicDiagnostics
from physical_ai_ops.adapters.event_azure_hubs import AzureEventHubsBus
from physical_ai_ops.adapters.mocks import (
    InMemoryEventBus,
    MockDiagnostics,
    MockHypothesisAggregator,
)
from physical_ai_ops.adapters.parser_hdf5 import GenericHdf5Parser
from physical_ai_ops.adapters.storage_azure_blob import AzureBlobStorage
from physical_ai_ops.adapters.storage_local import LocalDiskStorage
from physical_ai_ops.core.ports import DiagnosticsPort, EventBusPort, HypothesisPort, StoragePort
from physical_ai_ops.hypothesis.aggregator import RuleBasedHypothesisAggregator
from physical_ai_ops.pipeline.runner import PipelineService
from physical_ai_ops.schemas.models import ActionProposal, ControlMode, IngestEvent
from physical_ai_ops.sync_validator.scipy_sync import ScipySyncValidator


def chunk_paths_by_sizes(data_paths: list[Path], batch_sizes: list[int]) -> list[list[Path]]:
    if not batch_sizes or any(size <= 0 for size in batch_sizes):
        raise ValueError("batch_sizes must contain positive integers")
    batches: list[list[Path]] = []
    cursor = 0
    total = len(data_paths)
    idx = 0
    while cursor < total:
        size = batch_sizes[idx] if idx < len(batch_sizes) else batch_sizes[-1]
        batches.append(data_paths[cursor : cursor + size])
        cursor += size
        idx += 1
    return batches


def replay_in_batches(
    data_paths: list[Path],
    storage: StoragePort,
    event_bus: EventBusPort,
    batch_sizes: list[int],
    interval_sec: float = 30.0,
    on_batch_published: Callable[[int, list[Path]], ActionProposal | None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    **replay_kwargs: object,
) -> list[int]:
    batches = chunk_paths_by_sizes(data_paths, batch_sizes)
    counts: list[int] = []
    for batch_idx, batch_paths in enumerate(batches):
        sent = replay_local_files(
            batch_paths,
            storage=storage,
            event_bus=event_bus,
            **replay_kwargs,
        )
        counts.append(sent)
        if on_batch_published is not None:
            on_batch_published(batch_idx, batch_paths)
        if batch_idx < len(batches) - 1 and interval_sec > 0:
            sleep_fn(interval_sec)
    return counts


def replay_local_files(
    data_paths: list[Path],
    storage: StoragePort,
    event_bus: EventBusPort,
    site_id: str = "local_site",
    zone_id: str = "bench01",
    robot_id: str = "robot-01",
    robot_model: str = "generic_arm",
    control_mode: ControlMode = "vla",
    policy_version: str = "vla_v1.0.0",
    source_format: str = "hdf5",
) -> int:
    for path in data_paths:
        task_name = path.parent.name
        episode_id = f"{task_name}__{path.stem}"
        blob_uri = f"datasets/raw/{robot_id}/{episode_id}{path.suffix}"
        storage.upload_raw(blob_uri, path.read_bytes())

        event = IngestEvent(
            episode_id=episode_id,
            robot_id=robot_id,
            site_id=site_id,
            zone_id=zone_id,
            robot_type="arm",
            robot_model=robot_model,
            control_mode=control_mode,
            policy_version=policy_version,
            source_format=source_format,
            origin="real",
            blob_uri=blob_uri,
            metadata={"task_name": task_name, "source_path": str(path)},
        )
        event_bus.publish(event)
    return len(data_paths)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("data_files", nargs="+", type=Path)
    parser.add_argument(
        "--profile",
        type=Path,
        default=Path("configs/datasets/vifailback.yaml"),
    )
    parser.add_argument(
        "--diagnostics",
        choices=["mock", "opus"],
        default="mock",
    )
    parser.add_argument(
        "--model-config",
        type=Path,
        default=Path("configs/models/opus_5_5.yaml"),
    )
    parser.add_argument(
        "--prescription-config",
        type=Path,
        default=Path("configs/prescriptions/arm.yaml"),
    )
    parser.add_argument("--store-dir", type=Path, default=Path("output/local_store"))
    parser.add_argument("--storage", choices=["local", "azure"], default="local")
    parser.add_argument("--eventbus", choices=["memory", "azure"], default="memory")
    parser.add_argument("--batch-sizes", default="")
    parser.add_argument("--interval-sec", type=float, default=30.0)
    parser.add_argument("--site-id", default="local_site")
    parser.add_argument("--zone-id", default="bench01")
    parser.add_argument("--robot-id", default="robot-01")
    parser.add_argument("--robot-model", default="generic_arm")
    parser.add_argument("--control-mode", choices=["vla", "rule_based"], default="vla")
    parser.add_argument("--policy-version", default="vla_v1.0.0")
    args = parser.parse_args()

    storage: StoragePort = (
        AzureBlobStorage.from_env()
        if args.storage == "azure"
        else LocalDiskStorage(args.store_dir)
    )
    event_bus: EventBusPort = (
        AzureEventHubsBus.from_env()
        if args.eventbus == "azure"
        else InMemoryEventBus()
    )

    diagnoser: DiagnosticsPort
    hypothesis: HypothesisPort
    if args.diagnostics == "opus":
        diagnoser = AnthropicDiagnostics.from_yaml(args.model_config)
        hypothesis = RuleBasedHypothesisAggregator.from_yaml(args.prescription_config)
    else:
        diagnoser = MockDiagnostics()
        hypothesis = MockHypothesisAggregator()

    service = PipelineService(
        storage=storage,
        event_bus=event_bus,
        parser=GenericHdf5Parser.from_yaml(args.profile),
        sync=ScipySyncValidator(),
        diagnoser=diagnoser,
        hypothesis=hypothesis,
    )

    if args.batch_sizes.strip():
        sizes = [int(x.strip()) for x in args.batch_sizes.split(",") if x.strip()]
        last_proposal: ActionProposal | None = None

        def _run_batch(batch_idx: int, batch_paths: list[Path]) -> ActionProposal | None:
            nonlocal last_proposal
            last_proposal = service.run()
            print(f"[BATCH {batch_idx + 1}] sent={len(batch_paths)}")
            return last_proposal

        counts = replay_in_batches(
            args.data_files,
            storage=storage,
            event_bus=event_bus,
            batch_sizes=sizes,
            interval_sec=args.interval_sec,
            on_batch_published=_run_batch,
            site_id=args.site_id,
            zone_id=args.zone_id,
            robot_id=args.robot_id,
            robot_model=args.robot_model,
            control_mode=args.control_mode,
            policy_version=args.policy_version,
        )
        print(f"[DONE] batches={counts}, total={sum(counts)}")
        print("[DONE] proposal =", last_proposal.model_dump(mode="json") if last_proposal else None)
    else:
        replayed = replay_local_files(
            args.data_files,
            storage=storage,
            event_bus=event_bus,
            site_id=args.site_id,
            zone_id=args.zone_id,
            robot_id=args.robot_id,
            robot_model=args.robot_model,
            control_mode=args.control_mode,
            policy_version=args.policy_version,
        )
        proposal = service.run()
        print(f"[DONE] replayed={replayed}")
        print("[DONE] proposal =", proposal.model_dump(mode="json") if proposal else None)


if __name__ == "__main__":
    main()
