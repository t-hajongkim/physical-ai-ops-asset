from __future__ import annotations

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    backend_mode: Literal["local", "azure"] = "local"
    local_data_root: str = "./local_data"

    azure_storage_account_url: str | None = None
    azure_storage_container: str = "datasets"

    azure_eventhub_namespace: str | None = None
    azure_eventhub_name: str = "robot-telemetry"

    diagnostics_provider: Literal["azure_foundry", "claude_opus", "ms_qwen_bridge"] = (
        "azure_foundry"
    )
    azure_foundry_endpoint: str | None = None
    level1_deployment: str = "gpt-6.2-sol"
    level2_deployment: str = "gpt-6.2-astra"
