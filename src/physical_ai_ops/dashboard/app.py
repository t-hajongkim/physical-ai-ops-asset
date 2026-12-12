from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse

from physical_ai_ops.adapters.storage_azure_blob import AzureBlobStorage
from physical_ai_ops.hypothesis.aggregator import RuleBasedHypothesisAggregator

_REPORT_PREFIXES = ("datasets/reports/", "artifacts/diagnostics/")
_FRAME_TS_RE = re.compile(r"_(\d+(?:\.\d+)?)s\.jpe?g$", re.IGNORECASE)
_REPO_PRESCRIPTIONS_DIR = Path(__file__).resolve().parents[3] / "configs" / "prescriptions"


def _enrich_proposal_with_data_advice(proposal: dict[str, Any]) -> dict[str, Any]:
    if not proposal:
        return proposal
    sim = proposal.get("sim_augmentation")
    rule = proposal.get("rule_tuning")
    if (
        (isinstance(sim, dict) and sim.get("data_advice_plan"))
        or (isinstance(rule, dict) and rule.get("data_advice_plan"))
        or proposal.get("data_advice_plan")
    ):
        return proposal

    block = sim if isinstance(sim, dict) else (rule if isinstance(rule, dict) else {})
    domain = str(block.get("domain") or "arm")
    if not _is_safe_segment(domain):
        domain = "arm"
    cause_counts = block.get("cause_counts")
    if not isinstance(cause_counts, dict) or not cause_counts:
        top_cause = str(proposal.get("target_root_cause") or proposal.get("root_cause") or "unknown_failure")
        evidence_count = int(proposal.get("evidence_episodes") or 1)
        cause_counts = {top_cause: max(1, evidence_count)}

    yaml_candidates = [
        Path("configs") / "prescriptions" / f"{domain}.yaml",
        _REPO_PRESCRIPTIONS_DIR / f"{domain}.yaml",
    ]
    aggregator: RuleBasedHypothesisAggregator | None = None
    for candidate in yaml_candidates:
        if candidate.is_file():
            aggregator = RuleBasedHypothesisAggregator.from_yaml(candidate)
            break
    if aggregator is None:
        aggregator = RuleBasedHypothesisAggregator()

    plan = aggregator.build_data_advice_from_counts(cause_counts)
    enriched = dict(proposal)
    if isinstance(sim, dict):
        enriched["sim_augmentation"] = {**sim, "data_advice_plan": plan}
    elif isinstance(rule, dict):
        enriched["rule_tuning"] = {**rule, "data_advice_plan": plan}
    else:
        enriched["data_advice_plan"] = plan
    return enriched


def _merge_episode_payloads(
    l1_items: list[tuple[str, dict[str, Any]]],
    diag_items: list[tuple[str, dict[str, Any]]],
) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for fallback_id, data in l1_items:
        ep_id = data.get("episode_id") or fallback_id
        by_id[ep_id] = {
            "episode_id": ep_id,
            "verdict": data.get("verdict", "PASS"),
            "needs_deep_diagnosis": bool(data.get("needs_deep_diagnosis", False)),
            "root_cause": None,
            "failure_window_sec": None,
            "evidence": {},
            "l1": data,
            "diag": None,
        }

    for fallback_id, data in diag_items:
        ep_id = data.get("episode_id") or fallback_id
        entry = by_id.setdefault(ep_id, {"episode_id": ep_id})
        entry.update(
            {
                "verdict": data.get("verdict", entry.get("verdict", "FAIL")),
                "needs_deep_diagnosis": True,
                "root_cause": data.get("root_cause") or data.get("root_cause_category"),
                "failure_window_sec": data.get("failure_window_sec"),
                "evidence": data.get("evidence", {}),
                "diag": data,
            }
        )

    return [by_id[k] for k in sorted(by_id.keys())]


def _load_episodes_from_local(store_dir: Path) -> list[dict[str, Any]]:
    l1_items: list[tuple[str, dict[str, Any]]] = []
    diag_items: list[tuple[str, dict[str, Any]]] = []
    for rel_prefix in _REPORT_PREFIXES:
        diag_dir = store_dir / rel_prefix.rstrip("/")
        if not diag_dir.exists():
            continue
        for l1_file in sorted(diag_dir.glob("*_l1.json")):
            data = json.loads(l1_file.read_text(encoding="utf-8"))
            l1_items.append((l1_file.stem.removesuffix("_l1"), data))
        for diag_file in sorted(diag_dir.glob("*_diag.json")):
            data = json.loads(diag_file.read_text(encoding="utf-8"))
            diag_items.append((diag_file.stem.removesuffix("_diag"), data))
    return _merge_episode_payloads(l1_items, diag_items)


class _BlobEpisodeCache:
    def __init__(self, container: Any, ttl_sec: float = 3.0) -> None:
        self._container = container
        self._ttl_sec = ttl_sec
        self._blob_entries: dict[str, tuple[str | None, dict[str, Any]]] = {}
        self._cached_at: float | None = None
        self._cached_episodes: list[dict[str, Any]] = []

    def get_episodes(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if (
            self._ttl_sec > 0
            and self._cached_at is not None
            and (now - self._cached_at) < self._ttl_sec
        ):
            return self._cached_episodes

        seen_names: set[str] = set()
        l1_items: list[tuple[str, dict[str, Any]]] = []
        diag_items: list[tuple[str, dict[str, Any]]] = []

        for prefix in _REPORT_PREFIXES:
            raw_items = list(self._container.list_blobs(name_starts_with=prefix))
            raw_items.sort(key=lambda b: getattr(b, "name", str(b)))
            for blob_item in raw_items:
                blob_name = getattr(blob_item, "name", str(blob_item))
                if not (blob_name.endswith("_l1.json") or blob_name.endswith("_diag.json")):
                    continue
                seen_names.add(blob_name)
                etag = getattr(blob_item, "etag", None)
                cached = self._blob_entries.get(blob_name)
                if cached is not None and etag is not None and cached[0] == etag:
                    data = cached[1]
                else:
                    raw_bytes = self._container.get_blob_client(blob_name).download_blob().readall()
                    data = json.loads(raw_bytes.decode("utf-8"))
                    self._blob_entries[blob_name] = (etag, data)

                stem = blob_name.rsplit("/", 1)[-1]
                if blob_name.endswith("_l1.json"):
                    l1_items.append((stem.removesuffix("_l1.json"), data))
                else:
                    diag_items.append((stem.removesuffix("_diag.json"), data))

        for stale in list(self._blob_entries.keys()):
            if stale not in seen_names:
                del self._blob_entries[stale]

        self._cached_episodes = _merge_episode_payloads(l1_items, diag_items)
        self._cached_at = now
        return self._cached_episodes


def _parse_byte_range(range_header: str, total_size: int) -> tuple[int, int]:
    spec = range_header.strip()
    if not spec.startswith("bytes=") or total_size <= 0:
        raise HTTPException(status_code=416, detail="Invalid Range header")
    first_range = spec[len("bytes=") :].split(",", 1)[0].strip()
    if "-" not in first_range:
        raise HTTPException(status_code=416, detail="Invalid Range header")
    start_str, end_str = first_range.split("-", 1)
    if start_str == "":
        suffix = int(end_str)
        if suffix <= 0:
            raise HTTPException(status_code=416, detail="Invalid suffix range")
        start = max(0, total_size - suffix)
        end = total_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else total_size - 1
    if start < 0 or start >= total_size or end < start:
        raise HTTPException(
            status_code=416,
            detail="Range not satisfiable",
            headers={"Content-Range": f"bytes */{total_size}"},
        )
    return start, min(end, total_size - 1)


def _is_safe_segment(value: str) -> bool:
    return bool(value) and "/" not in value and "\\" not in value and ".." not in value


def _extract_frame_timestamp(name: str) -> float | None:
    match = _FRAME_TS_RE.search(name)
    return float(match.group(1)) if match else None


def _render_live_html(refresh_interval_sec: int) -> str:
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Physical AI Ops — Live Streaming Dashboard</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }}
  header {{ background: #0f172a; color: #f8fafc; padding: 14px 20px; display: flex; justify-content: space-between; align-items: center; }}
  main {{ max-width: 1440px; margin: 18px auto; padding: 0 16px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 16px; }}
  .prop-cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; margin-bottom: 10px; }}
  .prop-item {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; }}
  .prop-item .pk {{ font-size: 11px; color: #64748b; font-weight: 700; }}
  .prop-item .pv {{ font-size: 13px; font-weight: 800; color: #0f172a; margin-top: 4px; overflow-wrap: anywhere; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px; }}
  .k {{ font-size: 12px; color: #64748b; font-weight: 700; }}
  .v {{ font-size: 24px; font-weight: 800; margin-top: 4px; }}
  .split {{ display: grid; grid-template-columns: minmax(360px, 1.05fr) minmax(400px, 1.25fr); gap: 16px; align-items: start; }}
  @media (max-width: 960px) {{ .split {{ grid-template-columns: 1fr; }} }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; table-layout: fixed; }}
  th, td {{ padding: 8px 8px; border-bottom: 1px solid #e2e8f0; text-align: left; overflow-wrap: anywhere; vertical-align: top; }}
  th:nth-child(1), td:nth-child(1) {{ width: 38%; }}
  th:nth-child(2), td:nth-child(2) {{ width: 20%; }}
  th:nth-child(3), td:nth-child(3) {{ width: 24%; }}
  th:nth-child(4), td:nth-child(4) {{ width: 18%; }}
  tbody tr {{ cursor: pointer; }}
  tbody tr:hover {{ background: #f1f5f9; }}
  tbody tr.selected {{ background: #eff6ff; }}
  .badge {{ padding: 2px 7px; border-radius: 99px; font-size: 11px; font-weight: 800; display: inline-block; }}
  .FAIL {{ background: #fee2e2; color: #b91c1c; }}
  .INEFFICIENT_PASS {{ background: #fef3c7; color: #b45309; }}
  .PASS {{ background: #dcfce7; color: #15803d; }}
  video {{ width: 100%; border-radius: 8px; background: #0f172a; max-height: 320px; }}
  .btn {{ border: 1px solid #cbd5e1; background: #fff; color: #0f172a; padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer; }}
  .btn.primary {{ background: #2563eb; color: #fff; border-color: #2563eb; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 12px; align-items: center; }}
  .frames-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap: 8px; margin-bottom: 12px; }}
  .frame-card {{ border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; cursor: pointer; background: #f8fafc; }}
  .frame-card:hover {{ border-color: #2563eb; }}
  .frame-card img {{ width: 100%; height: 74px; object-fit: cover; display: block; }}
  .frame-ts {{ font-size: 11px; font-weight: 700; text-align: center; padding: 3px 4px; color: #334155; }}
  .kv-grid {{ display: grid; grid-template-columns: 120px 1fr; gap: 6px 10px; font-size: 12.5px; margin-bottom: 12px; }}
  .kv-key {{ color: #475569; font-weight: 700; overflow-wrap: anywhere; }}
  .kv-val {{ color: #0f172a; overflow-wrap: anywhere; }}
  .advice-section {{ margin: 12px 0; border-top: 1px solid #e2e8f0; padding-top: 12px; }}
  .advice-header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; }}
  .advice-headline {{ font-size: 13px; color: #1e293b; background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; padding: 8px 12px; margin-bottom: 10px; font-weight: 600; }}
  .advice-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; margin-bottom: 10px; }}
  .advice-card {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 10px; padding: 12px; display: flex; flex-direction: column; gap: 8px; }}
  .advice-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .prio-badge {{ font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 99px; color: #fff; background: #2563eb; }}
  .prio-P1 {{ background: #dc2626; }}
  .prio-P2 {{ background: #d97706; }}
  .prio-P3 {{ background: #2563eb; }}
  .advice-title {{ font-size: 13.5px; font-weight: 800; color: #0f172a; }}
  .advice-why {{ font-size: 12px; color: #475569; line-height: 1.45; }}
  .mix-bar {{ display: flex; height: 10px; border-radius: 99px; overflow: hidden; background: #e2e8f0; }}
  .mix-real {{ background: #2563eb; }}
  .mix-rec {{ background: #f59e0b; }}
  .mix-sim {{ background: #10b981; }}
  .mix-legend {{ display: flex; flex-wrap: wrap; gap: 10px; font-size: 11.5px; color: #334155; }}
  .mix-dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 4px; }}
  .chip-row {{ display: flex; flex-wrap: wrap; gap: 5px; }}
  .chip {{ background: #e2e8f0; color: #1e293b; font-size: 11px; font-weight: 600; padding: 2px 7px; border-radius: 6px; }}
  .cond-list {{ margin: 0; padding-left: 16px; font-size: 12px; color: #334155; line-height: 1.5; }}
  .advice-foot {{ display: flex; justify-content: space-between; flex-wrap: wrap; gap: 6px; font-size: 11.5px; color: #475569; border-top: 1px dashed #cbd5e1; padding-top: 6px; margin-top: auto; }}
  pre {{ background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 8px; overflow: auto; font-size: 12px; max-height: 320px; }}
</style>
</head>
<body>
<header>
  <div><b>Physical AI Ops Live Dashboard</b> <span id="status" style="font-size:12px;color:#93c5fd;margin-left:8px;">실시간 폴링 ({refresh_interval_sec}s)</span></div>
  <div id="updated" style="font-size:12px;color:#94a3b8;"></div>
</header>
<main>
  <div class="kpis">
    <div class="card"><div class="k">누적 에피소드</div><div class="v" id="k-total">0</div></div>
    <div class="card"><div class="k">FAIL</div><div class="v" style="color:#dc2626;" id="k-fail">0</div></div>
    <div class="card"><div class="k">INEFFICIENT_PASS</div><div class="v" style="color:#d97706;" id="k-ineff">0</div></div>
    <div class="card"><div class="k">PASS (L2 스킵)</div><div class="v" style="color:#16a34a;" id="k-pass">0</div></div>
  </div>
  <div class="card" style="margin-bottom:16px;">
    <div style="font-weight:800;margin-bottom:10px;">최신 처방전 요약 (action_proposal.yaml)</div>
    <div class="prop-cards" id="proposal-cards">
      <div class="prop-item"><div class="pk">처방 ID</div><div class="pv" id="p-id">대기 중</div></div>
      <div class="prop-item"><div class="pk">최다 실패 원인</div><div class="pv" id="p-cause">-</div></div>
      <div class="prop-item"><div class="pk">근거 건수</div><div class="pv" id="p-count">-</div></div>
      <div class="prop-item"><div class="pk">대상 정책</div><div class="pv" id="p-policy">-</div></div>
      <div class="prop-item"><div class="pk">권고 조치</div><div class="pv" id="p-action">-</div></div>
    </div>
    <div class="advice-section" id="data-advice-section" style="display:none;">
      <div class="advice-header">
        <div style="font-weight:800;font-size:13.5px;">Data Advice (필요 수집 데이터셋 가이드)</div>
        <div id="advice-totals" style="font-size:12px;font-weight:700;color:#1d4ed8;"></div>
      </div>
      <div class="advice-headline" id="advice-headline"></div>
      <div class="advice-grid" id="advice-grid"></div>
    </div>
    <details>
      <summary style="cursor:pointer;font-weight:700;font-size:12.5px;color:#475569;">원문 JSON 전체 키 보기</summary>
      <pre id="proposal" style="margin-top:8px;">대기 중...</pre>
    </details>
  </div>
  <div class="split">
    <div class="card">
      <div style="font-weight:800;margin-bottom:8px;">유입 에피소드 목록 (행 클릭 시 영상, 키프레임, 근거 표시)</div>
      <table>
        <thead><tr><th>Episode ID</th><th>Verdict</th><th>Root Cause</th><th>Failure Window</th></tr></thead>
        <tbody id="rows"></tbody>
      </table>
    </div>
    <div class="card" id="detail-panel">
      <div style="font-weight:800;margin-bottom:8px;">선택 에피소드 상세 (영상, 키프레임, 근거, 전체 JSON 키)</div>
      <div id="detail-empty" style="font-size:13px;color:#64748b;">왼쪽 목록에서 에피소드를 선택하면 MP4 영상과 진단 근거가 표시됩니다.</div>
      <div id="detail-body" style="display:none;">
        <div style="margin-bottom:8px;"><code id="d-id" style="font-weight:800;"></code> <span id="d-badge" class="badge"></span></div>
        <video id="d-video" controls playsinline preload="metadata"></video>
        <div id="d-video-msg" style="font-size:12px;color:#64748b;margin-top:4px;"></div>
        <div class="controls">
          <button type="button" class="btn primary" id="btn-jump">실패 구간 바로가기</button>
          <button type="button" class="btn" onclick="setSpeed(0.5)">0.5x</button>
          <button type="button" class="btn" onclick="setSpeed(1.0)">1.0x</button>
          <button type="button" class="btn" onclick="setSpeed(1.5)">1.5x</button>
        </div>
        <div style="font-weight:800;font-size:13px;margin:10px 0 6px;">키프레임 갤러리 (클릭 시 해당 시점 이동)</div>
        <div id="d-frames" class="frames-grid"></div>
        <div style="font-weight:800;font-size:13px;margin:10px 0 6px;">진단 근거 (Evidence Keys)</div>
        <div id="d-evidence" class="kv-grid"></div>
        <details>
          <summary style="cursor:pointer;font-weight:800;font-size:13px;margin-bottom:6px;">전체 진단 JSON 키 보기</summary>
          <pre id="d-raw"></pre>
        </details>
      </div>
    </div>
  </div>
</main>
<script>
let cachedEpisodes = [];
let selectedId = null;
let loadedVideoId = null;
let lastDetailHash = null;

function setSpeed(rate) {{
  const v = document.getElementById('d-video');
  if (v) v.playbackRate = rate;
}}

function seekTo(sec) {{
  const video = document.getElementById('d-video');
  if (!video) return;
  const target = Number(sec) || 0;
  if (video.readyState >= 1) {{
    video.currentTime = target;
    video.play().catch(() => {{}});
  }} else {{
    video.addEventListener('loadedmetadata', () => {{
      video.currentTime = target;
      video.play().catch(() => {{}});
    }}, {{ once: true }});
  }}
}}

async function loadFrames(episodeId) {{
  const host = document.getElementById('d-frames');
  host.innerHTML = '<div style="font-size:12px;color:#64748b;">키프레임 불러오는 중...</div>';
  try {{
    const res = await fetch('/api/episodes/' + encodeURIComponent(episodeId) + '/frames');
    if (!res.ok) {{
      host.innerHTML = '<div style="font-size:12px;color:#64748b;">저장된 키프레임 없음</div>';
      return;
    }}
    const data = await res.json();
    const frames = data.frames || [];
    if (!frames.length) {{
      host.innerHTML = '<div style="font-size:12px;color:#64748b;">저장된 키프레임 없음</div>';
      return;
    }}
    host.innerHTML = frames.map(f => `
      <div class="frame-card" onclick="seekTo(${{f.timestamp_sec ?? 0}})">
        <img src="${{f.url}}" alt="${{f.name}}" loading="lazy" />
        <div class="frame-ts">${{f.timestamp_sec !== null && f.timestamp_sec !== undefined ? f.timestamp_sec + 's' : f.name}}</div>
      </div>
    `).join('');
  }} catch (e) {{
    host.innerHTML = '<div style="font-size:12px;color:#64748b;">키프레임 로드 실패</div>';
  }}
}}

function renderDetail(ep) {{
  if (!ep) return;
  const hash = JSON.stringify(ep);
  if (hash === lastDetailHash && loadedVideoId === ep.episode_id) return;
  lastDetailHash = hash;

  document.getElementById('detail-empty').style.display = 'none';
  document.getElementById('detail-body').style.display = 'block';
  document.getElementById('d-id').textContent = ep.episode_id;
  const badge = document.getElementById('d-badge');
  badge.textContent = ep.verdict;
  badge.className = 'badge ' + ep.verdict;

  const video = document.getElementById('d-video');
  const vmsg = document.getElementById('d-video-msg');
  if (loadedVideoId !== ep.episode_id) {{
    loadedVideoId = ep.episode_id;
    video.src = '/api/videos/' + encodeURIComponent(ep.episode_id) + '.mp4';
    vmsg.textContent = '';
    video.onerror = () => {{ vmsg.textContent = 'MP4 영상 파일이 아직 없거나 스토리지에 업로드되지 않았습니다.'; }};
    loadFrames(ep.episode_id);
  }}

  const jumpBtn = document.getElementById('btn-jump');
  const win = ep.failure_window_sec;
  if (Array.isArray(win) && win.length >= 1) {{
    jumpBtn.disabled = false;
    jumpBtn.textContent = '실패 구간 바로가기 (' + win[0] + 's)';
    jumpBtn.onclick = () => seekTo(win[0]);
  }} else {{
    jumpBtn.disabled = true;
    jumpBtn.textContent = '실패 구간 없음';
  }}

  const evObj = ep.evidence || {{}};
  const evKeys = Object.keys(evObj);
  document.getElementById('d-evidence').innerHTML = evKeys.length
    ? evKeys.map(k => `<div class="kv-key">${{k}}</div><div class="kv-val">${{typeof evObj[k] === 'object' ? JSON.stringify(evObj[k]) : evObj[k]}}</div>`).join('')
    : '<div class="kv-val" style="color:#64748b;">근거 데이터 없음</div>';

  document.getElementById('d-raw').textContent = JSON.stringify(ep, null, 2);
}}

function esc(val) {{
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}}

function renderDataAdvice(plan) {{
  const sec = document.getElementById('data-advice-section');
  if (!plan || !Array.isArray(plan.recommendations) || !plan.recommendations.length) {{
    sec.style.display = 'none';
    return;
  }}
  sec.style.display = 'block';
  document.getElementById('advice-headline').textContent = plan.headline || '';
  document.getElementById('advice-totals').textContent =
    '권장 수집량 합계: 실로봇 ' + (plan.total_recommended_real_episodes ?? 0) +
    '건 + 시뮬레이션 ' + (plan.total_recommended_sim_episodes ?? 0) + '건';

  document.getElementById('advice-grid').innerHTML = plan.recommendations.map(rec => {{
    const mix = rec.dataset_mix || {{ real_teleop_ratio: 35, recovery_dagger_ratio: 20, sim_dr_ratio: 45 }};
    const rPct = Number(mix.real_teleop_ratio) || 0;
    const dPct = Number(mix.recovery_dagger_ratio) || 0;
    const sPct = Number(mix.sim_dr_ratio) || 0;
    const mods = (rec.required_modalities || []).map(m => `<span class="chip">${{esc(m)}}</span>`).join('');
    const conds = (rec.collection_conditions || []).map(c => `<li>${{esc(c)}}</li>`).join('');
    const prio = esc(rec.priority || 'P1');
    return `
      <div class="advice-card">
        <div class="advice-top">
          <div>
            <span class="prio-badge prio-${{prio}}">${{prio}}</span>
            <code style="margin-left:6px;font-weight:800;">${{esc(rec.root_cause)}}</code>
          </div>
          <span style="font-size:12px;font-weight:700;color:#475569;">${{esc(rec.observed_count)}}건 (${{esc(rec.share_pct)}}%)</span>
        </div>
        <div class="advice-title">${{esc(rec.title)}}</div>
        <div class="advice-why">${{esc(rec.why_needed)}}</div>
        <div>
          <div style="font-size:11.5px;font-weight:700;color:#475569;margin-bottom:4px;">권장 데이터셋 구성 비율</div>
          <div class="mix-bar">
            <div class="mix-real" style="width:${{rPct}}%"></div>
            <div class="mix-rec" style="width:${{dPct}}%"></div>
            <div class="mix-sim" style="width:${{sPct}}%"></div>
          </div>
          <div class="mix-legend" style="margin-top:4px;">
            <span><span class="mix-dot mix-real"></span>실로봇 텔레옵 ${{rPct}}%</span>
            <span><span class="mix-dot mix-rec"></span>회복 궤적(DAgger) ${{dPct}}%</span>
            <span><span class="mix-dot mix-sim"></span>시뮬 DR ${{sPct}}%</span>
          </div>
        </div>
        <div>
          <div style="font-size:11.5px;font-weight:700;color:#475569;margin-bottom:4px;">필수 센서 및 카메라</div>
          <div class="chip-row">${{mods}}</div>
        </div>
        <div>
          <div style="font-size:11.5px;font-weight:700;color:#475569;margin-bottom:4px;">구체적 수집 조건</div>
          <ul class="cond-list">${{conds}}</ul>
        </div>
        <div class="advice-foot">
          <span><b>수집량:</b> 실로봇 ${{esc(rec.recommended_real_episodes)}}건 / 시뮬 ${{esc(rec.recommended_sim_episodes)}}건</span>
          <span><b>품질 게이트:</b> ${{esc(rec.quality_gate)}}</span>
        </div>
      </div>
    `;
  }}).join('');
}}

function renderProposal(p) {{
  document.getElementById('proposal').textContent = JSON.stringify(p, null, 2);
  document.getElementById('p-id').textContent = p.hypothesis_id || '-';
  const ev = p.evidence_summary || {{}};
  document.getElementById('p-cause').textContent = p.target_root_cause || ev.top_root_cause || p.root_cause || '-';
  const countVal = p.evidence_episodes !== undefined ? p.evidence_episodes : ev.total_diagnosed;
  document.getElementById('p-count').textContent = countVal !== undefined ? (countVal + '건') : '-';
  document.getElementById('p-policy').textContent = p.target_policy_version || p.control_mode || '-';
  const rec = (p.sim_augmentation && p.sim_augmentation.scenario)
    || (p.rule_tuning && Object.keys(p.rule_tuning.parameter_adjustments || {{}}).join(', '))
    || p.recommended_action
    || '-';
  document.getElementById('p-action').textContent = rec;
  const plan = (p.sim_augmentation && p.sim_augmentation.data_advice_plan)
    || (p.rule_tuning && p.rule_tuning.data_advice_plan)
    || p.data_advice_plan
    || null;
  renderDataAdvice(plan);
}}

function selectEpisode(id) {{
  selectedId = id;
  renderTable();
  const ep = cachedEpisodes.find(e => e.episode_id === id);
  renderDetail(ep);
}}

function renderTable() {{
  document.getElementById('rows').innerHTML = cachedEpisodes.map(e => `
    <tr class="${{e.episode_id === selectedId ? 'selected' : ''}}" onclick="selectEpisode('${{e.episode_id}}')">
      <td><code>${{e.episode_id}}</code></td>
      <td><span class="badge ${{e.verdict}}">${{e.verdict}}</span></td>
      <td>${{e.root_cause || '-'}}</td>
      <td>${{e.failure_window_sec ? e.failure_window_sec.join('s ~ ') + 's' : '-'}}</td>
    </tr>
  `).join('');
}}

async function poll() {{
  const [sRes, pRes] = await Promise.all([fetch('/api/summary'), fetch('/api/proposal')]);
  const s = await sRes.json();
  cachedEpisodes = s.episodes || [];
  document.getElementById('k-total').textContent = s.total;
  document.getElementById('k-fail').textContent = s.verdicts.FAIL || 0;
  document.getElementById('k-ineff').textContent = s.verdicts.INEFFICIENT_PASS || 0;
  document.getElementById('k-pass').textContent = s.verdicts.PASS || 0;
  document.getElementById('updated').textContent = 'Updated: ' + new Date().toLocaleTimeString();
  if (!selectedId && cachedEpisodes.length > 0) {{
    selectedId = cachedEpisodes[0].episode_id;
  }}
  renderTable();
  if (selectedId) {{
    renderDetail(cachedEpisodes.find(e => e.episode_id === selectedId));
  }}
  if (pRes.ok) {{
    const p = await pRes.json();
    renderProposal(p);
  }}
}}
poll();
setInterval(poll, {refresh_interval_sec * 1000});
</script>
</body>
</html>"""


def create_app(
    store_dir: str | Path | None = None,
    videos_dir: str | Path | None = None,
    blob_container_client: Any = None,
    refresh_interval_sec: int = 3,
    summary_cache_ttl_sec: float = 3.0,
) -> FastAPI:
    use_blob = blob_container_client is not None
    root = Path(store_dir or "output/local_store").resolve()
    vdir = Path(videos_dir).resolve() if videos_dir else None
    blob_cache = (
        _BlobEpisodeCache(blob_container_client, ttl_sec=summary_cache_ttl_sec)
        if use_blob
        else None
    )

    def _get_episodes() -> list[dict[str, Any]]:
        if blob_cache is not None:
            return blob_cache.get_episodes()
        return _load_episodes_from_local(root)

    app = FastAPI(title="Physical AI Ops Dashboard", version="0.2.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _render_live_html(refresh_interval_sec=refresh_interval_sec)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        if use_blob:
            return {
                "status": "ok",
                "backend": "azure_blob",
                "container": getattr(blob_container_client, "container_name", "physical-ai-ops"),
            }
        return {"status": "ok", "backend": "local", "store_dir": str(root)}

    @app.get("/api/summary")
    def summary() -> dict[str, Any]:
        episodes = _get_episodes()
        verdict_counts = Counter(ep["verdict"] for ep in episodes)
        cause_counts = Counter(
            ep["root_cause"] for ep in episodes if ep.get("root_cause")
        )
        return {
            "total": len(episodes),
            "verdicts": dict(verdict_counts),
            "root_causes": dict(cause_counts.most_common()),
            "episodes": episodes,
        }

    @app.get("/api/episodes/{episode_id}")
    def get_episode(episode_id: str) -> dict[str, Any]:
        episodes = {ep["episode_id"]: ep for ep in _get_episodes()}
        if episode_id not in episodes:
            raise HTTPException(status_code=404, detail=f"Episode not found: {episode_id}")
        return episodes[episode_id]

    @app.get("/api/episodes/{episode_id}/frames")
    def list_frames(episode_id: str) -> dict[str, Any]:
        if not _is_safe_segment(episode_id):
            raise HTTPException(status_code=400, detail="Invalid episode_id")
        names: list[str] = []
        if use_blob:
            prefix = f"frames/{episode_id}/"
            items = list(blob_container_client.list_blobs(name_starts_with=prefix))
            for item in sorted(items, key=lambda b: getattr(b, "name", str(b))):
                blob_name = getattr(item, "name", str(item))
                fname = blob_name.rsplit("/", 1)[-1]
                if fname.lower().endswith((".jpg", ".jpeg")):
                    names.append(fname)
        else:
            fdir = root / "frames" / episode_id
            if fdir.exists():
                names = [
                    p.name
                    for p in sorted(fdir.iterdir())
                    if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg"}
                ]
        return {
            "episode_id": episode_id,
            "frames": [
                {
                    "name": fname,
                    "timestamp_sec": _extract_frame_timestamp(fname),
                    "url": f"/api/frames/{episode_id}/{fname}",
                }
                for fname in names
            ],
        }

    @app.get("/api/frames/{episode_id}/{frame_name}")
    def get_frame(episode_id: str, frame_name: str) -> Response:
        if not (_is_safe_segment(episode_id) and _is_safe_segment(frame_name)):
            raise HTTPException(status_code=400, detail="Invalid frame path")
        if use_blob:
            blob_client = blob_container_client.get_blob_client(f"frames/{episode_id}/{frame_name}")
            if hasattr(blob_client, "exists") and not blob_client.exists():
                raise HTTPException(status_code=404, detail="Frame not found")
            try:
                data = blob_client.download_blob().readall()
            except KeyError as exc:
                raise HTTPException(status_code=404, detail="Frame not found") from exc
            return Response(content=bytes(data), media_type="image/jpeg")

        target = (root / "frames" / episode_id / frame_name).resolve()
        frames_root = (root / "frames").resolve()
        if frames_root not in target.parents or not target.exists():
            raise HTTPException(status_code=404, detail="Frame not found")
        return FileResponse(target, media_type="image/jpeg")

    @app.get("/api/proposal")
    def get_proposal() -> dict[str, Any]:
        if use_blob:
            for blob_path in (
                "datasets/reports/action_proposal.yaml",
                "artifacts/proposals/action_proposal.yaml",
            ):
                blob_client = blob_container_client.get_blob_client(blob_path)
                if hasattr(blob_client, "exists") and not blob_client.exists():
                    continue
                try:
                    raw = blob_client.download_blob().readall().decode("utf-8")
                    return _enrich_proposal_with_data_advice(yaml.safe_load(raw) or {})
                except KeyError:
                    continue
            raise HTTPException(status_code=404, detail="No action_proposal.yaml found")

        candidates = [
            root / "datasets" / "reports" / "action_proposal.yaml",
            root / "artifacts" / "proposals" / "action_proposal.yaml",
        ]
        for proposal_path in candidates:
            if proposal_path.exists():
                return _enrich_proposal_with_data_advice(
                    yaml.safe_load(proposal_path.read_text(encoding="utf-8")) or {}
                )
        raise HTTPException(status_code=404, detail="No action_proposal.yaml found")

    @app.get("/api/videos/{episode_id}.mp4")
    def get_video(episode_id: str, request: Request) -> Response:
        if not _is_safe_segment(episode_id):
            raise HTTPException(status_code=404, detail="Video not available")

        if use_blob:
            blob_client = blob_container_client.get_blob_client(f"videos/{episode_id}.mp4")
            if hasattr(blob_client, "exists") and not blob_client.exists():
                raise HTTPException(status_code=404, detail=f"Video not found: {episode_id}")

            range_header = request.headers.get("range")
            if range_header and hasattr(blob_client, "get_blob_properties"):
                total = int(blob_client.get_blob_properties().size)
                start, end = _parse_byte_range(range_header, total)
                chunk_len = end - start + 1
                chunk = bytes(
                    blob_client.download_blob(offset=start, length=chunk_len).readall()
                )
                return Response(
                    content=chunk,
                    status_code=206,
                    media_type="video/mp4",
                    headers={
                        "Accept-Ranges": "bytes",
                        "Content-Range": f"bytes {start}-{end}/{total}",
                        "Content-Length": str(len(chunk)),
                    },
                )

            try:
                data = bytes(blob_client.download_blob().readall())
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=f"Video not found: {episode_id}") from exc

            if range_header:
                total = len(data)
                start, end = _parse_byte_range(range_header, total)
                chunk = data[start : end + 1]
                return Response(
                    content=chunk,
                    status_code=206,
                    media_type="video/mp4",
                    headers={
                        "Accept-Ranges": "bytes",
                        "Content-Range": f"bytes {start}-{end}/{total}",
                        "Content-Length": str(len(chunk)),
                    },
                )

            return Response(
                content=data,
                status_code=200,
                media_type="video/mp4",
                headers={
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(len(data)),
                },
            )

        if vdir is None:
            raise HTTPException(status_code=404, detail="Video not available")
        target = (vdir / f"{episode_id}.mp4").resolve()
        if vdir not in target.parents or not target.exists():
            raise HTTPException(status_code=404, detail=f"Video not found: {episode_id}")
        return FileResponse(target, media_type="video/mp4")

    return app


def get_default_app() -> FastAPI:
    if os.environ.get("AZURE_STORAGE_ACCOUNT_URL") or os.environ.get(
        "AZURE_STORAGE_CONNECTION_STRING"
    ):
        storage = AzureBlobStorage.from_env()
        return create_app(blob_container_client=storage.container_client)
    return create_app(
        store_dir=os.environ.get("PHYSICAL_AI_STORE_DIR", "output/local_store"),
        videos_dir=os.environ.get("PHYSICAL_AI_VIDEOS_DIR"),
    )
