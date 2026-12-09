from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml


class LocalDiskStorage:
    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _resolve(self, path: str) -> Path:
        clean = path.lstrip("/\\")
        target = (self.root_dir / clean).resolve()
        if self.root_dir not in target.parents and target != self.root_dir:
            raise ValueError(f"Path escapes storage root: {path}")
        return target

    def upload_raw(self, path: str, data: bytes) -> str:
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return path

    def read_bytes(self, path: str) -> bytes:
        target = self._resolve(path)
        return target.read_bytes()

    def save_json(self, path: str, data: dict[str, Any]) -> str:
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def save_yaml(self, path: str, data: dict[str, Any]) -> str:
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return path
