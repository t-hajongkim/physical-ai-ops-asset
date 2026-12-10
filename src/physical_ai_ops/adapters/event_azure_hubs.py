from __future__ import annotations

import os
from typing import Any

from physical_ai_ops.schemas.models import IngestEvent


def _make_event_data(body: str) -> Any:
    try:
        from azure.eventhub import EventData

        return EventData(body)
    except ImportError:
        return body.encode("utf-8")


def _decode_event_body(raw_event: Any) -> str:
    if hasattr(raw_event, "body_as_str"):
        return str(raw_event.body_as_str(encoding="UTF-8"))
    if isinstance(raw_event, bytes):
        return raw_event.decode("utf-8")
    return str(raw_event)


class AzureEventHubsBus:
    def __init__(
        self,
        producer_client: Any = None,
        consumer_client: Any = None,
        max_events: int = 64,
        max_wait_time: float = 5.0,
    ) -> None:
        self.producer_client = producer_client
        self.consumer_client = consumer_client
        self.max_events = max_events
        self.max_wait_time = max_wait_time

    @classmethod
    def from_env(
        cls,
        consumer_group: str = "$Default",
        max_events: int = 64,
        max_wait_time: float = 5.0,
    ) -> AzureEventHubsBus:
        from azure.eventhub import EventHubConsumerClient, EventHubProducerClient

        namespace = os.environ.get("AZURE_EVENTHUB_NAMESPACE")
        hub_name = os.environ.get("AZURE_EVENTHUB_NAME", "physical-ai-ingest")
        conn_str = os.environ.get("AZURE_EVENTHUB_CONNECTION_STRING")

        if namespace:
            from azure.identity import DefaultAzureCredential

            cred = DefaultAzureCredential()
            producer = EventHubProducerClient(
                fully_qualified_namespace=namespace,
                eventhub_name=hub_name,
                credential=cred,
            )
            consumer = EventHubConsumerClient(
                fully_qualified_namespace=namespace,
                eventhub_name=hub_name,
                consumer_group=consumer_group,
                credential=cred,
            )
        elif conn_str:
            producer = EventHubProducerClient.from_connection_string(
                conn_str=conn_str,
                eventhub_name=hub_name,
            )
            consumer = EventHubConsumerClient.from_connection_string(
                conn_str=conn_str,
                consumer_group=consumer_group,
                eventhub_name=hub_name,
            )
        else:
            raise ValueError(
                "Set AZURE_EVENTHUB_NAMESPACE or AZURE_EVENTHUB_CONNECTION_STRING."
            )

        return cls(
            producer_client=producer,
            consumer_client=consumer,
            max_events=max_events,
            max_wait_time=max_wait_time,
        )

    def publish(self, event: IngestEvent) -> None:
        self.publish_batch([event])

    def publish_batch(self, events: list[IngestEvent]) -> int:
        if self.producer_client is None:
            raise RuntimeError("EventHub producer_client is not configured.")
        if not events:
            return 0

        batch = self.producer_client.create_batch()
        sent = 0
        for event in events:
            payload = _make_event_data(event.model_dump_json())
            try:
                batch.add(payload)
            except ValueError:
                self.producer_client.send_batch(batch)
                batch = self.producer_client.create_batch()
                batch.add(payload)
            sent += 1

        if len(batch) > 0:
            self.producer_client.send_batch(batch)
        return sent

    def consume(self) -> list[IngestEvent]:
        if self.consumer_client is None:
            raise RuntimeError("EventHub consumer_client is not configured.")

        collected: list[IngestEvent] = []

        def _on_event_batch(partition_context: Any, event_batch: list[Any]) -> None:
            for item in event_batch:
                if len(collected) >= self.max_events:
                    break
                collected.append(
                    IngestEvent.model_validate_json(_decode_event_body(item))
                )
            if event_batch and hasattr(partition_context, "update_checkpoint"):
                partition_context.update_checkpoint(event_batch[-1])

        self.consumer_client.receive_batch(
            on_event_batch=_on_event_batch,
            max_batch_size=self.max_events,
            max_wait_time=self.max_wait_time,
            starting_position="-1",
        )
        return collected
