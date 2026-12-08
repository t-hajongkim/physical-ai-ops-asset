from pathlib import Path

from physical_ai_ops.adapters.mocks import (
    InMemoryEventBus,
    InMemoryStorage,
    MockDataParser,
    MockDiagnostics,
    MockHypothesisAggregator,
    PassThroughSync,
)
from physical_ai_ops.edge_replay.mock_replay import replay_from_json
from physical_ai_ops.pipeline.runner import PipelineService
from physical_ai_ops.schemas.models import ActionProposal


def test_mock_pipeline_end_to_end() -> None:
    storage = InMemoryStorage()
    event_bus = InMemoryEventBus()
    events_path = Path("data/mock/events.json")

    replayed = replay_from_json(events_path, storage=storage, event_bus=event_bus)
    assert replayed == 2

    service = PipelineService(
        storage=storage,
        event_bus=event_bus,
        parser=MockDataParser(),
        sync=PassThroughSync(),
        diagnoser=MockDiagnostics(),
        hypothesis=MockHypothesisAggregator(),
    )
    proposal = service.run()

    assert isinstance(proposal, ActionProposal)
    assert proposal.evidence_episodes == 1
    assert proposal.control_mode == "vla"
    assert proposal.target_site_ids == ["pyeongtaek_fab1"]
    assert proposal.target_zone_ids == ["lineA_station02"]
    assert proposal.target_policy_version == "vla_v1.2.0"
    assert "datasets/reports/ep_fail_diag.json" in storage.saved
    assert "datasets/reports/ep_ok_diag.json" not in storage.saved
    assert "datasets/reports/action_proposal.yaml" in storage.saved
