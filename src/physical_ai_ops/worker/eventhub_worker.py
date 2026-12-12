from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from physical_ai_ops.adapters.diagnostics_anthropic import AnthropicDiagnostics
from physical_ai_ops.adapters.event_azure_hubs import AzureEventHubsBus
from physical_ai_ops.adapters.mocks import MockDiagnostics, MockHypothesisAggregator
from physical_ai_ops.adapters.parser_hdf5 import GenericHdf5Parser
from physical_ai_ops.adapters.storage_azure_blob import AzureBlobStorage
from physical_ai_ops.core.ports import (
    DataParserPort,
    DiagnosticsPort,
    EventBusPort,
    HypothesisPort,
    StoragePort,
    SyncValidatorPort,
)
from physical_ai_ops.hypothesis.aggregator import RuleBasedHypothesisAggregator
from physical_ai_ops.schemas.models import DiagnosisResult
from physical_ai_ops.sync_validator.scipy_sync import ScipySyncValidator


def _select_keyframe_indices(total: int, max_frames: int) -> list[int]:
    if total <= 0:
        return []
    if total <= max_frames:
        return list(range(total))
    return sorted({round(i * (total - 1) / (max_frames - 1)) for i in range(max_frames)})


class EventHubWorker:
    def __init__(
        self,
        storage: StoragePort,
        event_bus: EventBusPort,
        parser: DataParserPort,
        sync: SyncValidatorPort,
        diagnoser: DiagnosticsPort,
        hypothesis: HypothesisPort,
        skip_existing: bool = True,
        max_keyframes: int = 8,
    ) -> None:
        self.storage = storage
        self.event_bus = event_bus
        self.parser = parser
        self.sync = sync
        self.diagnoser = diagnoser
        self.hypothesis = hypothesis
        self.skip_existing = skip_existing
        self.max_keyframes = max_keyframes
        self._diagnoses: dict[str, DiagnosisResult] = {}
        self._hydrated = False

    def _hydrate_existing_diagnoses(self) -> None:
        if self._hydrated:
            return
        self._hydrated = True
        container = getattr(self.storage, "container_client", None)
        if container is None or not hasattr(container, "list_blobs"):
            return
        for item in list(container.list_blobs(name_starts_with="datasets/reports/")):
            blob_name = getattr(item, "name", str(item))
            if not blob_name.endswith("_diag.json"):
                continue
            raw = container.get_blob_client(blob_name).download_blob().readall()
            diag = DiagnosisResult.model_validate(json.loads(raw.decode("utf-8")))
            self._diagnoses[diag.episode_id] = diag

    def _l1_exists(self, episode_id: str) -> bool:
        rel_path = f"datasets/reports/{episode_id}_l1.json"
        container = getattr(self.storage, "container_client", None)
        if container is not None:
            blob_name = (
                self.storage._blob_name(rel_path)
                if hasattr(self.storage, "_blob_name")
                else rel_path
            )
            client = container.get_blob_client(blob_name)
            if hasattr(client, "exists"):
                return bool(client.exists())
        return False

    def _upload_keyframes(
        self,
        episode_id: str,
        keyframes: list[bytes],
        timestamps_sec: list[float] | None,
    ) -> int:
        indices = _select_keyframe_indices(len(keyframes), self.max_keyframes)
        for out_idx, frame_idx in enumerate(indices):
            ts = (
                float(timestamps_sec[frame_idx])
                if timestamps_sec and frame_idx < len(timestamps_sec)
                else float(frame_idx) * 0.5
            )
            self.storage.upload_raw(
                f"frames/{episode_id}/frame_{out_idx:02d}_{ts:.2f}s.jpg",
                keyframes[frame_idx],
            )
        return len(indices)

    def run_once(self) -> int:
        self._hydrate_existing_diagnoses()
        events = self.event_bus.consume()
        if not events:
            return 0

        processed = 0
        for event in events:
            if self.skip_existing and self._l1_exists(event.episode_id):
                continue

            raw = self.storage.read_bytes(event.blob_uri)
            episode = self.parser.parse(raw, event)
            synced = self.sync.validate(episode)
            if synced.sync_report.status == "FAILED":
                continue

            self._upload_keyframes(
                event.episode_id,
                synced.episode.keyframes,
                synced.episode.metadata.get("keyframe_timestamps_sec"),
            )

            l1 = self.diagnoser.screen_level1(synced)
            self.storage.save_json(
                f"datasets/reports/{event.episode_id}_l1.json",
                l1.model_dump(mode="json"),
            )

            if l1.verdict != "PASS":
                diag = self.diagnoser.diagnose_level2(synced, l1)
                self.storage.save_json(
                    f"datasets/reports/{event.episode_id}_diag.json",
                    diag.model_dump(mode="json"),
                )
                self._diagnoses[diag.episode_id] = diag
                proposal = self.hypothesis.build_proposal(list(self._diagnoses.values()))
                self.storage.save_yaml(
                    "datasets/reports/action_proposal.yaml",
                    proposal.model_dump(mode="json"),
                )

            processed += 1

        return processed

    def run_forever(
        self,
        poll_interval_sec: float = 2.0,
        max_loops: int | None = None,
        sleep_fn: Any = time.sleep,
    ) -> int:
        total = 0
        loops = 0
        while max_loops is None or loops < max_loops:
            count = self.run_once()
            total += count
            loops += 1
            if count == 0 and (max_loops is None or loops < max_loops):
                sleep_fn(poll_interval_sec)
        return total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--diagnostics", choices=["opus", "mock"], default="opus")
    parser.add_argument("--profile", type=Path, default=Path("configs/datasets/vifailback.yaml"))
    parser.add_argument("--model-config", type=Path, default=Path("configs/models/opus_5_5.yaml"))
    parser.add_argument(
        "--prescription-config",
        type=Path,
        default=Path("configs/prescriptions/arm.yaml"),
    )
    parser.add_argument("--consumer-group", default="$Default")
    parser.add_argument("--poll-interval-sec", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--no-skip-existing", action="store_true")
    args = parser.parse_args()

    storage = AzureBlobStorage.from_env()
    event_bus = AzureEventHubsBus.from_env(consumer_group=args.consumer_group)
    parser_adapter = GenericHdf5Parser.from_yaml(args.profile)
    sync_validator = ScipySyncValidator()

    diagnoser: DiagnosticsPort
    hypothesis: HypothesisPort
    if args.diagnostics == "opus":
        diagnoser = AnthropicDiagnostics.from_yaml(args.model_config)
        hypothesis = RuleBasedHypothesisAggregator.from_yaml(args.prescription_config)
    else:
        diagnoser = MockDiagnostics()
        hypothesis = MockHypothesisAggregator()

    worker = EventHubWorker(
        storage=storage,
        event_bus=event_bus,
        parser=parser_adapter,
        sync=sync_validator,
        diagnoser=diagnoser,
        hypothesis=hypothesis,
        skip_existing=not args.no_skip_existing,
    )

    if args.once:
        processed = worker.run_once()
        print(f"[WORKER] processed={processed}")
    else:
        worker.run_forever(poll_interval_sec=args.poll_interval_sec)


if __name__ == "__main__":
    main()
