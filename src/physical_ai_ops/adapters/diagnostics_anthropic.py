from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from pydantic import BaseModel, Field

from physical_ai_ops.schemas.models import (
    DiagnosisResult,
    Level1Screening,
    SyncedEpisode,
    Verdict,
)

VALID_VERDICTS: set[str] = {"PASS", "INEFFICIENT_PASS", "FAIL"}


class DiagnosticsModelConfig(BaseModel):
    provider: str = "anthropic"
    model_id: str = "claude-opus-5-5"
    l1_max_tokens: int = Field(default=2048, ge=1024)
    l2_max_tokens: int = Field(default=4096, ge=1024)
    l1_max_frames: int = Field(default=16, ge=1)
    l2_max_frames: int = Field(default=32, ge=1)
    l1_system_prompt: str = Field(min_length=1)
    l2_system_prompt: str = Field(min_length=1)

    @classmethod
    def from_yaml(cls, path: str | Path) -> DiagnosticsModelConfig:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls.model_validate(raw)


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Empty response text from diagnostics model")

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        parsed = json.loads(fence_match.group(1))
        if isinstance(parsed, dict):
            return parsed

    start = cleaned.find("{")
    if start != -1:
        depth = 0
        in_str = False
        escape = False
        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if escape:
                escape = False
                continue
            if ch == "\\" and in_str:
                escape = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        parsed = json.loads(cleaned[start : idx + 1])
                        if isinstance(parsed, dict):
                            return parsed
                        break

    raise ValueError(f"Could not extract JSON object from model response: {cleaned[:200]}")


def _select_frames(
    keyframes: list[bytes],
    keyframe_timestamps: list[float],
    episode_timestamps: list[float],
    max_frames: int,
) -> list[tuple[float, bytes]]:
    if not keyframes:
        return []

    if len(keyframe_timestamps) == len(keyframes):
        times = keyframe_timestamps
    elif episode_timestamps:
        times = [
            round(float(t), 3)
            for t in np.linspace(
                episode_timestamps[0], episode_timestamps[-1], num=len(keyframes)
            )
        ]
    else:
        times = [float(i) for i in range(len(keyframes))]

    if len(keyframes) <= max_frames:
        return list(zip(times, keyframes))

    indices = np.linspace(0, len(keyframes) - 1, num=max_frames, dtype=int)
    seen: list[int] = list(dict.fromkeys(int(i) for i in indices))
    return [(times[i], keyframes[i]) for i in seen]


def _summarize_telemetry(synced: SyncedEpisode) -> str:
    ep = synced.episode
    ts = ep.timestamps_sec
    duration = round(ts[-1] - ts[0], 3) if len(ts) >= 2 else 0.0
    lines = [
        f"episode_id: {ep.episode_id}",
        f"task_name: {ep.metadata.get('task_name', 'unknown')}",
        f"robot_type: {ep.robot_type}, control_mode: {ep.control_mode}, policy_version: {ep.policy_version}",
        f"duration_sec: {duration}, num_steps: {len(ts)}, sync_status: {synced.sync_report.status} (skew={synced.sync_report.clock_skew_ms}ms)",
    ]
    for name, values in ep.signals.items():
        if not values:
            continue
        arr = np.asarray(values, dtype=np.float64)
        peak_idx = int(np.argmax(np.abs(arr)))
        peak_t = round(ts[peak_idx], 3) if peak_idx < len(ts) else 0.0
        lines.append(
            f"signal.{name}: min={float(np.min(arr)):.3f}, mean={float(np.mean(arr)):.3f}, "
            f"max={float(np.max(arr)):.3f}, abs_peak={float(np.abs(arr[peak_idx])):.3f} at t={peak_t}s"
        )
    return "\n".join(lines)


def _detect_media_type(frame: bytes) -> str:
    if frame.startswith(b"\x89PNG"):
        return "image/png"
    if frame.startswith(b"RIFF") and frame[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _resolve_anthropic_api_key() -> str | None:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as reg:
                value, _ = winreg.QueryValueEx(reg, "ANTHROPIC_API_KEY")
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except OSError:
            return None
    return None


class AnthropicDiagnostics:
    def __init__(
        self,
        config: DiagnosticsModelConfig,
        client: Any | None = None,
    ) -> None:
        self.config = config
        self._client = client

    @classmethod
    def from_yaml(
        cls,
        path: str | Path,
        client: Any | None = None,
    ) -> AnthropicDiagnostics:
        return cls(DiagnosticsModelConfig.from_yaml(path), client=client)

    def _get_client(self) -> Any:
        if self._client is None:
            import anthropic

            api_key = _resolve_anthropic_api_key()
            if not api_key:
                raise RuntimeError("ANTHROPIC_API_KEY is not set")
            self._client = anthropic.Anthropic(api_key=api_key)
        return self._client

    def _build_content_blocks(
        self,
        synced: SyncedEpisode,
        max_frames: int,
        extra_text: str = "",
    ) -> list[dict[str, Any]]:
        ep = synced.episode
        selected = _select_frames(
            keyframes=ep.keyframes,
            keyframe_timestamps=ep.metadata.get("keyframe_timestamps_sec", []),
            episode_timestamps=ep.timestamps_sec,
            max_frames=max_frames,
        )
        blocks: list[dict[str, Any]] = [
            {"type": "text", "text": _summarize_telemetry(synced)}
        ]
        if extra_text:
            blocks.append({"type": "text", "text": extra_text})
        for idx, (sec, frame) in enumerate(selected, start=1):
            blocks.append({"type": "text", "text": f"Frame {idx}/{len(selected)} at t={sec:.2f}s"})
            blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": _detect_media_type(frame),
                        "data": base64.b64encode(frame).decode("ascii"),
                    },
                }
            )
        return blocks

    def _call_model(
        self,
        system_prompt: str,
        content_blocks: list[dict[str, Any]],
        max_tokens: int,
    ) -> str:
        client = self._get_client()
        response = client.messages.create(
            model=self.config.model_id,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": content_blocks}],
        )
        text_parts = [
            getattr(block, "text", "")
            for block in getattr(response, "content", [])
            if getattr(block, "type", None) == "text"
        ]
        return "\n".join(part for part in text_parts if part)

    def screen_level1(self, synced: SyncedEpisode) -> Level1Screening:
        blocks = self._build_content_blocks(synced, max_frames=self.config.l1_max_frames)
        raw_text = self._call_model(
            system_prompt=self.config.l1_system_prompt,
            content_blocks=blocks,
            max_tokens=self.config.l1_max_tokens,
        )
        data = _extract_json_object(raw_text)
        raw_verdict = str(data.get("verdict", "FAIL")).upper().strip()
        verdict: Verdict = raw_verdict if raw_verdict in VALID_VERDICTS else "FAIL"
        needs_deep = bool(data.get("needs_deep_diagnosis", verdict != "PASS"))
        if verdict != "PASS":
            needs_deep = True

        return Level1Screening(
            episode_id=synced.episode.episode_id,
            model=self.config.model_id,
            verdict=verdict,
            needs_deep_diagnosis=needs_deep,
        )

    def diagnose_level2(
        self, synced: SyncedEpisode, l1: Level1Screening
    ) -> DiagnosisResult:
        ep = synced.episode
        l1_context = f"level1_verdict: {l1.verdict}, level1_model: {l1.model}"
        blocks = self._build_content_blocks(
            synced,
            max_frames=self.config.l2_max_frames,
            extra_text=l1_context,
        )
        raw_text = self._call_model(
            system_prompt=self.config.l2_system_prompt,
            content_blocks=blocks,
            max_tokens=self.config.l2_max_tokens,
        )
        data = _extract_json_object(raw_text)

        window: tuple[float, float] | None = None
        raw_window = data.get("failure_window_sec")
        if isinstance(raw_window, (list, tuple)) and len(raw_window) == 2:
            start_sec = float(raw_window[0])
            end_sec = float(raw_window[1])
            if end_sec < start_sec:
                start_sec, end_sec = end_sec, start_sec
            window = (round(start_sec, 3), round(end_sec, 3))

        raw_evidence = data.get("evidence")
        evidence: dict[str, str] = {}
        if isinstance(raw_evidence, dict):
            evidence = {str(k): str(v) for k, v in raw_evidence.items()}

        root_cause = str(data.get("root_cause_category") or "unknown_failure").strip()

        return DiagnosisResult(
            episode_id=ep.episode_id,
            site_id=ep.site_id,
            zone_id=ep.zone_id,
            robot_type=ep.robot_type,
            control_mode=ep.control_mode,
            policy_version=ep.policy_version,
            verdict=l1.verdict,
            needs_deep_diagnosis=l1.needs_deep_diagnosis,
            level1_screening=l1,
            level2_provider=f"{self.config.provider}:{self.config.model_id}",
            failure_window_sec=window,
            root_cause_category=root_cause,
            evidence=evidence,
        )
