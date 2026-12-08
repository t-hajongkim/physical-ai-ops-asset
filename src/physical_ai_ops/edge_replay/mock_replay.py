from __future__ import annotations

import json
from pathlib import Path

from physical_ai_ops.core.ports import EventBusPort, StoragePort


def replay_from_json(
    events_path: str | Path,
    storage: StoragePort,
    event_bus: EventBusPort,
) -> int:
    items = json.loads(Path(events_path).read_text(encoding="utf-8"))
    for item in items:
        event = dict(item)
        payload = event.pop("mock_payload", "mock-raw").encode("utf-8")
        storage.upload_raw(event["raw_blob_uri"], payload)
        event_bus.publish(event)
    return len(items)
