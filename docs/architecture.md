# Architecture

```mermaid
flowchart LR
    Edge["Edge Replay (HDF5 / MP4 / JSONL)"] -->|Raw media| Blob["ADLS Gen2 (datasets/raw/)"]
    Edge -->|Claim-Check JSON| EH["Azure Event Hubs"]
    Blob -->|BlobCreated| EG["Azure Event Grid"]
    EG --> Sync["Sync Validator (Hz + Clock Skew)"]
    EH --> Sync
    Sync -->|datasets/converted/| L1["Level 1 Screening (GPT-6.2 Sol / Qwen3-VL)"]
    L1 -->|Flagged anomalies| L2["Level 2 Deep Diagnosis (GPT-6.2 Astra / Opus 5.5)"]
    L2 -->|diagnosis_record.json| Hyp["Hypothesis Engine"]
    Hyp -->|datasets/reports/| Out["hypothesis.json + scenario_config.yaml"]
    Out --> UI["Phase 1 Dashboard"]
    Out -.->|Phase 2| Sim["Isaac Sim / Cosmos Transfer / AzureML"]
```
