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


def _build_checkpoint_store(
    checkpoint_container: str | None = None,
    credential: Any = None,
) -> Any:
    container = checkpoint_container or os.environ.get(
        "AZURE_EVENTHUB_CHECKPOINT_CONTAINER"
    )
    if not container:
        return None

    account_url = os.environ.get("AZURE_STORAGE_ACCOUNT_URL")
    conn_str = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not account_url and not conn_str:
        return None

    from azure.eventhub.extensions.checkpointstoreblob import BlobCheckpointStore

    if account_url:
        if credential is None:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential()
        return BlobCheckpointStore(
            blob_account_url=account_url,
            container_name=container,
            credential=credential,
        )
    return BlobCheckpointStore.from_connection_string(
        conn_str=conn_str,
        container_name=container,
    )


class AzureEventHubsBus:
    def __init__(
        self,
        producer_client: Any = None,
        consumer_client: Any = None,
        max_events: int = 64,
        max_wait_time: float = 5.0,
        starting_position: str = "-1",
    ) -> None:
        self.producer_client = producer_client
        self.consumer_client = consumer_client
        self.max_events = max_events
        self.max_wait_time = max_wait_time
        self.starting_position = starting_position

    @classmethod
    def from_env(
        cls,
        consumer_group: str = "$Default",
        max_events: int = 64,
        max_wait_time: float = 5.0,
        checkpoint_container: str | None = None,
        starting_position: str = "-1",
    ) -> AzureEventHubsBus:
        from azure.eventhub import EventHubConsumerClient, EventHubProducerClient

        namespace = os.environ.get("AZURE_EVENTHUB_NAMESPACE")
        hub_name = os.environ.get("AZURE_EVENTHUB_NAME", "physical-ai-ingest")
        conn_str = os.environ.get("AZURE_EVENTHUB_CONNECTION_STRING")

        if namespace:
            from azure.identity import DefaultAzureCredential

            cred = DefaultAzureCredential()
            checkpoint_store = _build_checkpoint_store(
                checkpoint_container=checkpoint_container,
                credential=cred,
            )
            producer = EventHubProducerClient(
                fully_qualified_namespace=namespace,
                eventhub_name=hub_name,
                credential=cred,
            )
            consumer_kwargs: dict[str, Any] = {
                "fully_qualified_namespace": namespace,
                "eventhub_name": hub_name,
                "consumer_group": consumer_group,
                "credential": cred,
            }
            if checkpoint_store is not None:
                consumer_kwargs["checkpoint_store"] = checkpoint_store
            consumer = EventHubConsumerClient(**consumer_kwargs)
        elif conn_str:
            checkpoint_store = _build_checkpoint_store(
                checkpoint_container=checkpoint_container,
            )
            producer = EventHubProducerClient.from_connection_string(
                conn_str=conn_str,
                eventhub_name=hub_name,
            )
            consumer_kwargs = {
                "conn_str": conn_str,
                "consumer_group": consumer_group,
                "eventhub_name": hub_name,
            }
            if checkpoint_store is not None:
                consumer_kwargs["checkpoint_store"] = checkpoint_store
            consumer = EventHubConsumerClient.from_connection_string(**consumer_kwargs)
        else:
            raise ValueError(
                "Set AZURE_EVENTHUB_NAMESPACE or AZURE_EVENTHUB_CONNECTION_STRING."
            )

        return cls(
            producer_client=producer,
            consumer_client=consumer,
            max_events=max_events,
            max_wait_time=max_wait_time,
            starting_position=starting_position,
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
            last_processed: Any = None
            for item in event_batch:
                if len(collected) >= self.max_events:
                    break
                collected.append(
                    IngestEvent.model_validate_json(_decode_event_body(item))
                )
                last_processed = item
            if last_processed is not None and hasattr(partition_context, "update_checkpoint"):
                partition_context.update_checkpoint(last_processed)

        self.consumer_client.receive_batch(
            on_event_batch=_on_event_batch,
            max_batch_size=self.max_events,
            max_wait_time=self.max_wait_time,
            starting_position=self.starting_position,
        )
        return collected
