# Physical AI Ops Asset

Off-loop robotics diagnostics and data-flywheel pipeline built on a Ports and Adapters architecture.

## Physical AI Ops — Clustered File Architecture Graph

```mermaid
flowchart LR
    subgraph C1["1. Producer & Edge Replay"]
        direction TB
        events["data/mock/events.json<br/>Mock Ingest Events"]
        replay["edge_replay/mock_replay.py<br/>replay_from_json()"]
        local_replay["edge_replay/local_replay.py<br/>30s Batch Streaming & CLI"]
        azure_runner["scripts/run_azure_vifailback.py<br/>ViFailback Azure Batch Sender (--publish-only)"]
        p_ros2["Future: edge_replay/ros2_live.py"]
    end

    subgraph C2["2. Shared Hub & Infrastructure"]
        direction TB
        hub["StoragePort + EventBusPort<br/>InMemoryStorage / InMemoryEventBus"]
        local_storage["adapters/storage_local.py<br/>LocalDiskStorage"]
        p_blob["adapters/storage_azure_blob.py<br/>AzureBlobStorage (Private Endpoint + RBAC)"]
        p_eh["adapters/event_azure_hubs.py<br/>AzureEventHubsBus (Pydantic JSON + MI)"]
    end

    subgraph C3["3. Core Ports & Pydantic Contracts"]
        direction TB
        ports["core/ports.py<br/>6 Protocol Interfaces (0 lines changed)"]
        models["schemas/models.py<br/>Pydantic 5 Standard Models (0 lines changed)"]
        tests["tests/ (schemas + mock + step3 + step4 + step5)<br/>pytest 23/23 PASSED"]
    end

    subgraph C4["4. Pipeline Entry, YAML Configs & Domain Adapters"]
        direction TB
        runner["pipeline/runner.py<br/>PipelineService (Sync Gate + L1 PASS Gate)"]
        eh_worker["worker/eventhub_worker.py<br/>Dedicated Event Hubs Consumer Worker"]
        mocks["adapters/mocks.py<br/>6 Mock Implementations"]
        yaml_cfg["configs/datasets/vifailback.yaml<br/>Dataset Key & 0.5s Keyframe Profile"]
        hdf5_parser["adapters/parser_hdf5.py<br/>GenericHdf5Parser (YAML-driven)"]
        scipy_sync["sync_validator/scipy_sync.py<br/>ScipySyncValidator (30Hz + Skew Gate)"]
        model_cfg["configs/models/opus_5_5.yaml<br/>Claude Opus 5.5 L1/L2 Korean Prompts"]
        diag_opus["adapters/diagnostics_anthropic.py<br/>AnthropicDiagnostics (L1 + L2)"]
        presc_cfg["configs/prescriptions/*.yaml<br/>Domain Catalogs (arm.yaml, amr.yaml)"]
        hyp_agg["hypothesis/aggregator.py<br/>RuleBasedHypothesisAggregator (YAML-driven)"]
        p_mcap["Future: adapters/parser_ros2_mcap.py"]
    end

    subgraph C5["5. Presentation & Azure IaC"]
        direction TB
        p_dash["dashboard/app.py<br/>Blob 206 Partial Stream + TTL/ETag Cache + 8-Frame Gallery"]
        p_tf["infra/terraform/ (main.tf + terraform.tfvars.example)<br/>VNet, Private Endpoints, ACR, Key Vault, RBAC, ACA"]
    end

    events --> replay
    replay -->|upload_raw / publish| hub
    local_replay -->|upload_raw / publish| local_storage
    local_replay -->|upload_raw / publish| p_blob
    azure_runner -->|upload_raw / publish_batch| p_blob
    azure_runner -->|publish_batch| p_eh
    hub -->|consume / read_bytes| runner
    local_storage -->|read_bytes| runner
    p_blob -->|read_bytes| eh_worker
    p_eh -->|receive_batch| eh_worker
    ports -.->|contracts| runner
    models -.->|types| ports
    models -.->|verify| tests
    yaml_cfg -.->|Hdf5DatasetProfile| hdf5_parser
    model_cfg -.->|DiagnosticsModelConfig| diag_opus
    presc_cfg -.->|PrescriptionCatalog| hyp_agg
    runner -->|DI| mocks
    runner -->|DI| hdf5_parser
    runner -->|DI| scipy_sync
    runner -->|DI| diag_opus
    runner -->|DI| hyp_agg
    eh_worker -->|DI| hdf5_parser
    eh_worker -->|DI| diag_opus
    eh_worker -->|DI| hyp_agg
    runner -.->|save_json / save_yaml| local_storage
    eh_worker -.->|save_json / save_yaml / frames| p_blob
    local_storage -.->|poll reports| p_dash
    p_blob -.->|TTL/ETag cache + 206 stream| p_dash

    classDef producer fill:#161b22,stroke:#a78bfa,stroke-width:2px,color:#f8fafc
    classDef core fill:#161b22,stroke:#f59e0b,stroke-width:2px,color:#f8fafc
    classDef entry fill:#161b22,stroke:#38bdf8,stroke-width:2px,color:#f8fafc
    classDef mock fill:#161b22,stroke:#ffffff,stroke-width:2px,color:#f8fafc
    classDef test fill:#161b22,stroke:#22c55e,stroke-width:2px,color:#f8fafc
    classDef planned fill:#1b2028,stroke:#475569,stroke-width:1px,color:#94a3b8

    class events,replay,local_replay,azure_runner producer
    class hub,local_storage,p_blob,p_eh,ports,models,yaml_cfg,model_cfg,presc_cfg core
    class runner,eh_worker,hdf5_parser,scipy_sync,diag_opus,hyp_agg,p_dash,p_tf entry
    class mocks mock
    class tests test
    class p_ros2,p_mcap planned
```

> Colored borders = Implemented (Step 1 to Step 5) | White border = Mock implementations | Dark gray = Future extensions
>
> Detailed module walkthrough and data flow: [`STRUCTURE.md`](./STRUCTURE.md) | Step-by-step Azure deployment guide: [`INSTRUCTION.md`](./INSTRUCTION.md)

## Implementation Progress

| Step | Scope | Status |
| :---: | :--- | :---: |
| **Step 1** | 6 Ports (`core/ports.py`), Mock Adapters, JSON Replay, `PipelineService` | Done |
| **Step 2** | 5 Pydantic Contracts (`schemas/models.py`) with `site_id`, `zone_id`, `policy_version`, `pytest` 7/7 | Done |
| **Step 3** | `LocalDiskStorage`, YAML-driven `GenericHdf5Parser` (`configs/datasets/vifailback.yaml`), `ScipySyncValidator` (30Hz), `local_replay.py`, `pytest` 12/12 | Done |
| **Step 4** | 0.5s Keyframe Extraction, `AnthropicDiagnostics` (`configs/models/opus_5_5.yaml`), Multi-Domain YAML `RuleBasedHypothesisAggregator` (`configs/prescriptions/arm.yaml`, `amr.yaml`), 52/52 ViFailback Live Opus 5.5 Benchmark (`FAIL: 39`, `INEFFICIENT_PASS: 5`, `PASS: 8` L2-skipped), `pytest` 17/17 | Done |
| **Step 5** | `AzureBlobStorage`, `AzureEventHubsBus`, VNet + Private Endpoint (Blob, Key Vault) + ACR (`AcrPull`) parameterized Terraform (`infra/terraform/terraform.tfvars.example`), dedicated `EventHubWorker` Container App, Azure Blob Dashboard (TTL/ETag cache, `206` Range `offset`/`length` partial MP4 streaming, 8-keyframe gallery, 5 proposal cards), Korean Opus prompts, `scripts/run_azure_vifailback.py`, `pytest` 23/23 | Done (P0 + P2 Verified) |

## Quick Start

```bash
# Run all unit and integration tests (23/23, offline)
pytest -v

# Run mock pipeline
PYTHONPATH=src python -m physical_ai_ops.pipeline.runner

# Run local HDF5 pipeline with 30s batch streaming
PYTHONPATH=src python -m physical_ai_ops.edge_replay.local_replay path/to/*.hdf5 \
  --profile configs/datasets/vifailback.yaml \
  --batch-sizes 10,10,10,2,10,10 \
  --interval-sec 30

# Run live Claude Opus 5.5 diagnostics + YAML domain prescription
PYTHONPATH=src python -m physical_ai_ops.edge_replay.local_replay path/to/episode_0.hdf5 \
  --profile configs/datasets/vifailback.yaml \
  --diagnostics opus \
  --model-config configs/models/opus_5_5.yaml \
  --prescription-config configs/prescriptions/arm.yaml \
  --control-mode vla

# Start FastAPI live polling dashboard
PYTHONPATH=src uvicorn physical_ai_ops.dashboard.app:get_default_app --factory --port 8000
```
