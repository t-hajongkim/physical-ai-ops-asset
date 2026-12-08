from __future__ import annotations

from pathlib import Path

from physical_ai_ops.adapters.mocks import (
    InMemoryEventBus,
    InMemoryStorage,
    MockDataParser,
    MockDiagnostics,
    MockHypothesisAggregator,
    PassThroughSync,
)
from physical_ai_ops.core.ports import (
    DataParserPort,
    DiagnosticsPort,
    EventBusPort,
    HypothesisPort,
    StoragePort,
    SyncValidatorPort,
)
from physical_ai_ops.edge_replay.mock_replay import replay_from_json
from physical_ai_ops.schemas.models import ActionProposal, DiagnosisResult


class PipelineService:
    def __init__(
        self,
        storage: StoragePort,
        event_bus: EventBusPort,
        parser: DataParserPort,
        sync: SyncValidatorPort,
        diagnoser: DiagnosticsPort,
        hypothesis: HypothesisPort,
    ) -> None:
        self.storage = storage
        self.event_bus = event_bus
        self.parser = parser
        self.sync = sync
        self.diagnoser = diagnoser
        self.hypothesis = hypothesis

    def run(self) -> ActionProposal | None:
        diagnoses: list[DiagnosisResult] = []

        for event in self.event_bus.consume():
            raw = self.storage.read_bytes(event.blob_uri)
            episode = self.parser.parse(raw, event)
            synced = self.sync.validate(episode)

            if synced.sync_report.status == "FAILED":
                continue

            l1 = self.diagnoser.screen_level1(synced)
            if l1.verdict == "PASS":
                continue

            diag = self.diagnoser.diagnose_level2(synced, l1)
            self.storage.save_json(
                f"datasets/reports/{event.episode_id}_diag.json",
                diag.model_dump(mode="json"),
            )
            diagnoses.append(diag)

        if not diagnoses:
            return None

        proposal = self.hypothesis.build_proposal(diagnoses)
        self.storage.save_yaml(
            "datasets/reports/action_proposal.yaml",
            proposal.model_dump(mode="json"),
        )
        return proposal


def main(events_path: str = "data/mock/events.json") -> None:
    storage = InMemoryStorage()
    event_bus = InMemoryEventBus()

    replayed = replay_from_json(Path(events_path), storage=storage, event_bus=event_bus)

    service = PipelineService(
        storage=storage,
        event_bus=event_bus,
        parser=MockDataParser(),
        sync=PassThroughSync(),
        diagnoser=MockDiagnostics(),
        hypothesis=MockHypothesisAggregator(),
    )
    proposal = service.run()
    print(f"[DONE] replayed={replayed}, saved_keys={list(storage.saved.keys())}")
    print("[DONE] proposal =", proposal.model_dump(mode="json") if proposal else None)


if __name__ == "__main__":
    main()
