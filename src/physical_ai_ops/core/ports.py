from __future__ import annotations

from typing import Any, Protocol

from physical_ai_ops.schemas.models import (
    ActionProposal,
    DiagnosisResult,
    IngestEvent,
    Level1Screening,
    SyncedEpisode,
    UnifiedEpisode,
)


class StoragePort(Protocol):
    def upload_raw(self, path: str, data: bytes) -> str: ...
    def read_bytes(self, path: str) -> bytes: ...
    def save_json(self, path: str, data: dict[str, Any]) -> str: ...
    def save_yaml(self, path: str, data: dict[str, Any]) -> str: ...


class EventBusPort(Protocol):
    def publish(self, event: IngestEvent) -> None: ...
    def consume(self) -> list[IngestEvent]: ...


class DataParserPort(Protocol):
    def can_parse(self, source_format: str) -> bool: ...
    def parse(self, raw_bytes: bytes, event: IngestEvent) -> UnifiedEpisode: ...


class SyncValidatorPort(Protocol):
    def validate(self, episode: UnifiedEpisode) -> SyncedEpisode: ...


class DiagnosticsPort(Protocol):
    def screen_level1(self, synced: SyncedEpisode) -> Level1Screening: ...
    def diagnose_level2(
        self, synced: SyncedEpisode, l1: Level1Screening
    ) -> DiagnosisResult: ...


class HypothesisPort(Protocol):
    def build_proposal(self, diagnoses: list[DiagnosisResult]) -> ActionProposal: ...
