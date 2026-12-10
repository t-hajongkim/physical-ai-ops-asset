from __future__ import annotations

import json
import os
from pathlib import PurePosixPath
from typing import Any

import yaml


class AzureBlobStorage:
    def __init__(self, container_client: Any, prefix: str = "") -> None:
        self.container_client = container_client
        self.prefix = prefix.strip("/")

    @classmethod
    def from_env(
        cls,
        container_name: str | None = None,
        prefix: str = "",
    ) -> AzureBlobStorage:
        from azure.storage.blob import BlobServiceClient

        container = container_name or os.environ.get("AZURE_STORAGE_CONTAINER", "physical-ai-ops")
        account_url = os.environ.get("AZURE_STORAGE_ACCOUNT_URL")
        conn_str = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")

        if account_url:
            from azure.identity import DefaultAzureCredential

            service = BlobServiceClient(account_url=account_url, credential=DefaultAzureCredential())
        elif conn_str:
            service = BlobServiceClient.from_connection_string(conn_str)
        else:
            raise ValueError(
                "Set AZURE_STORAGE_ACCOUNT_URL or AZURE_STORAGE_CONNECTION_STRING."
            )

        return cls(container_client=service.get_container_client(container), prefix=prefix)

    def _blob_name(self, path: str) -> str:
        normalized = path.replace("\\", "/").lstrip("/")
        parts = PurePosixPath(normalized).parts
        if not parts or ".." in parts:
            raise ValueError(f"Invalid blob path: {path}")
        rel = "/".join(parts)
        return f"{self.prefix}/{rel}" if self.prefix else rel

    def upload_raw(self, path: str, data: bytes) -> str:
        blob = self.container_client.get_blob_client(self._blob_name(path))
        blob.upload_blob(data, overwrite=True)
        return path

    def read_bytes(self, path: str) -> bytes:
        blob = self.container_client.get_blob_client(self._blob_name(path))
        downloader = blob.download_blob()
        return bytes(downloader.readall())

    def save_json(self, path: str, data: dict[str, Any]) -> str:
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        return self.upload_raw(path, payload)

    def save_yaml(self, path: str, data: dict[str, Any]) -> str:
        payload = yaml.safe_dump(data, sort_keys=False, allow_unicode=True).encode("utf-8")
        return self.upload_raw(path, payload)
