from __future__ import annotations

from typing import Any, Protocol

from schemas.models import (
    DiagnosisRecord,
    ScenarioConfig,
    ScreeningResult,
    TelemetryEvent,
)


class StoragePort(Protocol):
    def upload_raw(self, local_path: str, blob_path: str) -> str: ...
    def save_json(self, blob_path: str, payload: dict[str, Any]) -> str: ...
    def save_yaml(self, blob_path: str, payload: dict[str, Any]) -> str: ...
    def read_bytes(self, blob_path: str) -> bytes: ...


class EventBusPort(Protocol):
    def publish(self, event: TelemetryEvent) -> None: ...
    def consume(self) -> list[TelemetryEvent]: ...


class DiagnosticsProvider(Protocol):
    def screen_level1(
        self, keyframes: list[bytes], meta: dict[str, Any]
    ) -> ScreeningResult: ...

    def diagnose_level2(
        self,
        keyframes: list[bytes],
        sensor_summary: dict[str, Any],
        level1: ScreeningResult,
    ) -> DiagnosisRecord: ...


class HypothesisGenerator(Protocol):
    def build_config(self, records: list[DiagnosisRecord]) -> ScenarioConfig: ...
