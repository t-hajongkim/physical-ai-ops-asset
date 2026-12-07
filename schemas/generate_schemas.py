from __future__ import annotations

import json
from pathlib import Path

from schemas.models import (
    DiagnosisRecord,
    ScenarioConfig,
    ScreeningResult,
    SyncReport,
    TelemetryEvent,
)

MODELS = {
    "telemetry_event.schema.json": TelemetryEvent,
    "sync_report.schema.json": SyncReport,
    "screening_result.schema.json": ScreeningResult,
    "diagnosis_record.schema.json": DiagnosisRecord,
    "scenario_config.schema.json": ScenarioConfig,
}


def generate(output_dir: Path | None = None) -> list[Path]:
    target = output_dir or (Path(__file__).parent / "generated")
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, model_cls in MODELS.items():
        path = target / filename
        path.write_text(
            json.dumps(model_cls.model_json_schema(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        written.append(path)
    return written


if __name__ == "__main__":
    for p in generate():
        print(f"Generated {p}")
