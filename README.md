# Physical AI Ops Asset

Off-loop robotics diagnostics and data-flywheel pipeline built on a Ports and Adapters architecture.

## Physical AI Ops — Clustered File Architecture Graph

```mermaid
flowchart LR
    subgraph C1["1. Producer & Edge Replay"]
        direction TB
        events["data/mock/events.json<br/>Mock Ingest Events"]
        replay["edge_replay/mock_replay.py<br/>replay_from_json()"]
        local_replay["Step 3: edge_replay/local_replay.py<br/>replay_local_files()"]
        p_ros2["Future: edge_replay/ros2_live.py"]
    end

    subgraph C2["2. Shared Hub & Infrastructure"]
        direction TB
        hub["StoragePort + EventBusPort<br/>InMemoryStorage / InMemoryEventBus"]
        local_storage["Step 3: adapters/storage_local.py<br/>LocalDiskStorage"]
        p_blob["Step 5: adapters/storage_azure_blob.py"]
        p_eh["Step 5: adapters/event_azure_hubs.py"]
    end

    subgraph C3["3. Core Ports & Pydantic Contracts"]
        direction TB
        ports["core/ports.py<br/>6 Protocol Interfaces"]
        models["schemas/models.py<br/>Pydantic 5 Standard Models"]
        tests["tests/ (schemas + mock + step3)<br/>pytest 12/12 PASSED"]
    end

    subgraph C4["4. Pipeline Entry & Domain Adapters"]
        direction TB
        runner["pipeline/runner.py<br/>PipelineService (Sync Gate + L1 PASS Gate)"]
        mocks["adapters/mocks.py<br/>6 Mock Implementations"]
        yaml_cfg["Step 3: configs/datasets/vifailback.yaml<br/>Dataset Key & Gripper Profile"]
        hdf5_parser["Step 3: adapters/parser_hdf5.py<br/>GenericHdf5Parser (YAML-driven)"]
        scipy_sync["Step 3: sync_validator/scipy_sync.py<br/>ScipySyncValidator (30Hz + Skew Gate)"]
        p_mcap["Future: adapters/parser_ros2_mcap.py"]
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
    local_replay -->|upload_raw / publish| local_storage
    hub -->|consume / read_bytes| runner
    local_storage -->|read_bytes| runner
    ports -.->|contracts| runner
    models -.->|types| ports
    models -.->|verify| tests
    yaml_cfg -.->|Hdf5DatasetProfile| hdf5_parser
    runner -->|DI| mocks
    runner -->|DI| hdf5_parser
    runner -->|DI| scipy_sync
    runner -.->|save_json / save_yaml| local_storage

    classDef producer fill:#161b22,stroke:#a78bfa,stroke-width:2px,color:#f8fafc
    classDef core fill:#161b22,stroke:#f59e0b,stroke-width:2px,color:#f8fafc
    classDef entry fill:#161b22,stroke:#38bdf8,stroke-width:2px,color:#f8fafc
    classDef mock fill:#161b22,stroke:#ffffff,stroke-width:2px,color:#f8fafc
    classDef test fill:#161b22,stroke:#22c55e,stroke-width:2px,color:#f8fafc
    classDef planned fill:#1b2028,stroke:#475569,stroke-width:1px,color:#94a3b8

    class events,replay,local_replay producer
    class hub,local_storage,ports,models,yaml_cfg core
    class runner,hdf5_parser,scipy_sync entry
    class mocks mock
    class tests test
    class p_ros2,p_blob,p_eh,p_mcap,p_l2,p_hyp,p_dash,p_tf planned
```

> Colored borders = Implemented (Step 1 to Step 3) | White border = Mock implementations | Dark gray = Planned (Step 4 to Step 5)

## Implementation Progress

| Step | Scope | Status |
| :---: | :--- | :---: |
| **Step 1** | 6 Ports (`core/ports.py`), Mock Adapters, JSON Replay, `PipelineService` | Done |
| **Step 2** | 5 Pydantic Contracts (`schemas/models.py`) with `site_id`, `zone_id`, `policy_version`, `pytest` 7/7 | Done |
| **Step 3** | `LocalDiskStorage`, YAML-driven `GenericHdf5Parser` (`configs/datasets/vifailback.yaml`), `ScipySyncValidator` (30Hz), `local_replay.py`, `pytest` 12/12 | Done |
| **Step 4** | Azure AI Foundry L1/L2 Diagnostics, Hypothesis Aggregator (VLA and Rule-based YAML) | Planned |
| **Step 5** | Azure Blob Storage, Event Hubs, Terraform IaC, Ops Dashboard | Planned |

## Quick Start

```bash
# Run all unit and integration tests (12/12)
pytest -v

# Run Step 1-2 mock pipeline
PYTHONPATH=src python -m physical_ai_ops.pipeline.runner

# Run Step 3 local HDF5 pipeline with YAML dataset profile
PYTHONPATH=src python -m physical_ai_ops.edge_replay.local_replay path/to/episode_0.hdf5 --profile configs/datasets/vifailback.yaml
```
