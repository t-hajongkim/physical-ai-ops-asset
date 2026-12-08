# Physical AI Ops Asset

Off-loop robotics diagnostics and data-flywheel pipeline built on a Ports and Adapters architecture.

## Physical AI Ops — Clustered File Architecture Graph

```mermaid
flowchart LR
    subgraph C1["1. Producer & Edge Replay"]
        direction TB
        events["data/mock/events.json<br/>Mock Ingest Events"]
        replay["edge_replay/mock_replay.py<br/>replay_from_json()"]
        p_vifail["Step 3: edge_replay/vifailback_replay.py"]
        p_ros2["Future: edge_replay/ros2_live.py"]
    end

    subgraph C2["2. Shared Hub & Infrastructure"]
        direction TB
        hub["StoragePort + EventBusPort<br/>InMemoryStorage / InMemoryEventBus"]
        p_local["Step 3: adapters/storage_local.py"]
        p_blob["Step 5: adapters/storage_azure_blob.py"]
        p_eh["Step 5: adapters/event_azure_hubs.py"]
    end

    subgraph C3["3. Core Ports & Pydantic Contracts"]
        direction TB
        ports["core/ports.py<br/>6 Protocol Interfaces"]
        models["schemas/models.py<br/>Pydantic 5 Standard Models"]
        tests["tests/test_schemas.py + test_pipeline_mock.py<br/>pytest 7/7 PASSED"]
    end

    subgraph C4["4. Pipeline Entry & Domain Adapters"]
        direction TB
        runner["pipeline/runner.py<br/>PipelineService (Sync Gate + L1 PASS Gate)"]
        mocks["adapters/mocks.py<br/>6 Mock Implementations"]
        p_hdf5["Step 3: adapters/parser_vifailback.py"]
        p_mcap["Future: adapters/parser_ros2_mcap.py"]
        p_sync["Step 3: sync_validator/scipy_sync.py"]
        p_l2["Step 4: adapters/vlm_foundry.py"]
        p_hyp["Step 4: hypothesis/aggregator.py"]
    end

    subgraph C5["5. Presentation & Azure IaC"]
        direction TB
        p_dash["Step 5: dashboard/app.py"]
        p_tf["Step 5: infra/terraform/main.tf"]
    end

    events --> replay
    replay -->|upload_raw / publish| hub
    hub -->|consume / read_bytes| runner
    ports -.->|contracts| runner
    models -.->|types| ports
    models -.->|verify| tests
    runner -->|DI| mocks
    runner -.->|save_json / save_yaml| hub

    classDef producer fill:#161b22,stroke:#a78bfa,stroke-width:2px,color:#f8fafc
    classDef core fill:#161b22,stroke:#f59e0b,stroke-width:2px,color:#f8fafc
    classDef entry fill:#161b22,stroke:#38bdf8,stroke-width:2px,color:#f8fafc
    classDef mock fill:#161b22,stroke:#ffffff,stroke-width:2px,color:#f8fafc
    classDef test fill:#161b22,stroke:#22c55e,stroke-width:2px,color:#f8fafc
    classDef planned fill:#1b2028,stroke:#475569,stroke-width:1px,color:#94a3b8

    class events,replay producer
    class hub,ports,models core
    class runner entry
    class mocks mock
    class tests test
    class p_vifail,p_ros2,p_local,p_blob,p_eh,p_hdf5,p_mcap,p_sync,p_l2,p_hyp,p_dash,p_tf planned
```

> Colored borders = Implemented (Step 1 and Step 2) | White border = Mock implementations | Dark gray = Planned (Step 3 to Step 5)

## Implementation Progress

| Step | Scope | Status |
| :---: | :--- | :---: |
| **Step 1** | 6 Ports (`core/ports.py`), Mock Adapters, JSON Replay, `PipelineService` | Done |
| **Step 2** | 5 Pydantic Contracts (`schemas/models.py`) with `site_id`, `zone_id`, `policy_version`, `pytest` 7/7 | Done |
| **Step 3** | Real Data Parsers (ViFailback HDF5, RoboLab JSONL), Scipy 30Hz Sync, Local Storage | Planned |
| **Step 4** | Azure AI Foundry L1/L2 Diagnostics, Hypothesis Aggregator (VLA and Rule-based YAML) | Planned |
| **Step 5** | Azure Blob Storage, Event Hubs, Terraform IaC, Ops Dashboard | Planned |

## Quick Start

```bash
pytest -v
PYTHONPATH=src python -m physical_ai_ops.pipeline.runner
```
