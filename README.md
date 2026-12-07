# Physical AI Ops Asset

Azure-native Phase 1 diagnostic pipeline template designed to align with [Microsoft Physical AI Toolchain](https://github.com/microsoft/physical-ai-toolchain) (`T1`/`T2` storage layout and `T5` Fleet Intelligence front-end).

## Scope

1. **Ingest**: Edge telemetry replay (`Claim-Check` pattern: raw media/HDF5 to ADLS Gen2, JSON metadata to Event Hubs).
2. **Sync & Validate**: Multi-rate Hz resampling/interpolation and clock-skew validation to `datasets/converted/`.
3. **2-Tier Diagnostics (Level 1 + Level 2)**:
   - **Level 1 Screening**: Fast triage across all episodes (e.g., `gpt-6.2-sol` or MS Toolchain `Qwen3-VL`).
   - **Level 2 Deep Diagnosis**: Multimodal root-cause analysis on flagged anomalies only (e.g., `gpt-6.2-astra` or `claude-opus-5-5`).
4. **Hypothesis & Scenario Config**: Aggregates data gaps into `hypothesis.json` and `scenario_config.yaml` for downstream simulation augmentation.

## Repository Layout

```text
physical-ai-ops-asset/
├── infra/terraform/                # Azure IaC (ADLS Gen2, Event Hubs, Event Grid, Foundry)
├── schemas/                        # Pydantic data contracts + JSON Schema generator
├── src/physical_ai_ops/
│   ├── core/                       # Protocol interfaces (ports.py) and runtime config
│   ├── adapters/                   # Pluggable Storage, EventBus, and VLM adapters
│   ├── edge_replay/                # Dataset replay sender (HDF5/MP4/JSONL)
│   ├── sync_validator/             # Hz resampling and clock-skew validator
│   ├── hypothesis/                 # Data gap aggregation -> scenario_config.yaml
│   ├── pipeline/                   # Orchestration runner (--backend local|azure)
│   └── dashboard/                  # Diagnostic UI integration
├── tests/                          # Unit and schema contract tests
├── docs/                           # Architecture documentation
└── pyproject.toml                  # Python 3.12, uv, ruff, pytest
```

## Quick Start

```bash
uv sync
uv run python schemas/generate_schemas.py
uv run pytest
```
