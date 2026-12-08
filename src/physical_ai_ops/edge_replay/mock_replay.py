from __future__ import annotations

import json
from pathlib import Path

from physical_ai_ops.core.ports import EventBusPort, StoragePort
from physical_ai_ops.schemas.models import IngestEvent


def replay_from_json(
    events_path: str | Path,
    storage: StoragePort,
    event_bus: EventBusPort,
) -> int:
    items = json.loads(Path(events_path).read_text(encoding="utf-8"))
    for item in items:
        raw_item = dict(item)
        payload = raw_item.pop("mock_payload", "mock-raw").encode("utf-8")
        event = IngestEvent.model_validate(raw_item)
        storage.upload_raw(event.blob_uri, payload)
        event_bus.publish(event)
    return len(items)
