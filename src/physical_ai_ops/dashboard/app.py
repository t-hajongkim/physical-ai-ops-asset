from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse


def _load_episodes(store_dir: Path) -> list[dict[str, Any]]:
    diag_dirs = [
        store_dir / "datasets" / "reports",
        store_dir / "artifacts" / "diagnostics",
    ]

    by_id: dict[str, dict[str, Any]] = {}
    for diag_dir in diag_dirs:
        if not diag_dir.exists():
            continue
        for l1_file in sorted(diag_dir.glob("*_l1.json")):
            data = json.loads(l1_file.read_text(encoding="utf-8"))
            ep_id = data.get("episode_id") or l1_file.stem.removesuffix("_l1")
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

        for diag_file in sorted(diag_dir.glob("*_diag.json")):
            data = json.loads(diag_file.read_text(encoding="utf-8"))
            ep_id = data.get("episode_id") or diag_file.stem.removesuffix("_diag")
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
  main {{ max-width: 1400px; margin: 18px auto; padding: 0 16px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 16px; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px; }}
  .k {{ font-size: 12px; color: #64748b; font-weight: 700; }}
  .v {{ font-size: 24px; font-weight: 800; margin-top: 4px; }}
  .split {{ display: grid; grid-template-columns: minmax(360px, 1.1fr) minmax(380px, 1.2fr); gap: 16px; align-items: start; }}
  @media (max-width: 960px) {{ .split {{ grid-template-columns: 1fr; }} }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #e2e8f0; text-align: left; }}
  tbody tr {{ cursor: pointer; }}
  tbody tr:hover {{ background: #f1f5f9; }}
  tbody tr.selected {{ background: #eff6ff; }}
  .badge {{ padding: 2px 8px; border-radius: 99px; font-size: 11px; font-weight: 800; }}
  .FAIL {{ background: #fee2e2; color: #b91c1c; }}
  .INEFFICIENT_PASS {{ background: #fef3c7; color: #b45309; }}
  .PASS {{ background: #dcfce7; color: #15803d; }}
  video {{ width: 100%; border-radius: 8px; background: #0f172a; max-height: 320px; }}
  .btn {{ border: 1px solid #cbd5e1; background: #fff; color: #0f172a; padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer; }}
  .btn.primary {{ background: #2563eb; color: #fff; border-color: #2563eb; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 12px; align-items: center; }}
  .kv-grid {{ display: grid; grid-template-columns: 140px 1fr; gap: 6px 10px; font-size: 12px; margin-bottom: 12px; }}
  .kv-key {{ color: #475569; font-weight: 700; word-break: break-all; }}
  .kv-val {{ color: #0f172a; word-break: break-word; }}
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
    <div style="font-weight:800;margin-bottom:8px;">최신 처방전 전체 키 (action_proposal.yaml)</div>
    <pre id="proposal">대기 중...</pre>
  </div>
  <div class="split">
    <div class="card">
      <div style="font-weight:800;margin-bottom:8px;">유입 에피소드 목록 (행 클릭 시 영상 및 전체 키 표시)</div>
      <table>
        <thead><tr><th>Episode ID</th><th>Verdict</th><th>Root Cause</th><th>Failure Window</th></tr></thead>
        <tbody id="rows"></tbody>
      </table>
    </div>
    <div class="card" id="detail-panel">
      <div style="font-weight:800;margin-bottom:8px;">선택 에피소드 상세 (영상, 근거, 전체 JSON 키)</div>
      <div id="detail-empty" style="font-size:13px;color:#64748b;">왼쪽 목록에서 에피소드를 선택하면 MP4 영상과 모든 진단 키가 표시됩니다.</div>
      <div id="detail-body" style="display:none;">
        <div style="margin-bottom:8px;"><code id="d-id" style="font-weight:800;"></code> <span id="d-badge" class="badge"></span></div>
        <video id="d-video" controls playsinline></video>
        <div id="d-video-msg" style="font-size:12px;color:#64748b;margin-top:4px;"></div>
        <div class="controls">
          <button type="button" class="btn primary" id="btn-jump">실패 구간 바로가기</button>
          <button type="button" class="btn" onclick="setSpeed(0.5)">0.5x</button>
          <button type="button" class="btn" onclick="setSpeed(1.0)">1.0x</button>
          <button type="button" class="btn" onclick="setSpeed(1.5)">1.5x</button>
        </div>
        <div style="font-weight:800;font-size:13px;margin:10px 0 6px;">진단 근거 (Evidence Keys)</div>
        <div id="d-evidence" class="kv-grid"></div>
        <details open>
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

function setSpeed(rate) {{
  const v = document.getElementById('d-video');
  if (v) v.playbackRate = rate;
}}

function renderDetail(ep) {{
  if (!ep) return;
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
    video.onerror = () => {{ vmsg.textContent = 'MP4 영상 파일이 아직 없거나 PHYSICAL_AI_VIDEOS_DIR가 설정되지 않았습니다.'; }};
  }}

  const jumpBtn = document.getElementById('btn-jump');
  const win = ep.failure_window_sec;
  if (Array.isArray(win) && win.length >= 1) {{
    jumpBtn.disabled = false;
    jumpBtn.textContent = '실패 구간 바로가기 (' + win[0] + 's)';
    jumpBtn.onclick = () => {{ video.currentTime = Number(win[0]) || 0; video.play(); }};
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
    document.getElementById('proposal').textContent = JSON.stringify(p, null, 2);
  }}
}}
poll();
setInterval(poll, {refresh_interval_sec * 1000});
</script>
</body>
</html>"""


def create_app(
    store_dir: str | Path,
    videos_dir: str | Path | None = None,
    refresh_interval_sec: int = 3,
) -> FastAPI:
    root = Path(store_dir).resolve()
    vdir = Path(videos_dir).resolve() if videos_dir else None

    app = FastAPI(title="Physical AI Ops Dashboard", version="0.1.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _render_live_html(refresh_interval_sec=refresh_interval_sec)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "store_dir": str(root)}

    @app.get("/api/summary")
    def summary() -> dict[str, Any]:
        episodes = _load_episodes(root)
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
        episodes = {ep["episode_id"]: ep for ep in _load_episodes(root)}
        if episode_id not in episodes:
            raise HTTPException(status_code=404, detail=f"Episode not found: {episode_id}")
        return episodes[episode_id]

    @app.get("/api/proposal")
    def get_proposal() -> dict[str, Any]:
        candidates = [
            root / "datasets" / "reports" / "action_proposal.yaml",
            root / "artifacts" / "proposals" / "action_proposal.yaml",
        ]
        for proposal_path in candidates:
            if proposal_path.exists():
                return yaml.safe_load(proposal_path.read_text(encoding="utf-8")) or {}
        raise HTTPException(status_code=404, detail="No action_proposal.yaml found")

    @app.get("/api/videos/{episode_id}.mp4")
    def get_video(episode_id: str) -> FileResponse:
        if vdir is None or "/" in episode_id or "\\" in episode_id or ".." in episode_id:
            raise HTTPException(status_code=404, detail="Video not available")
        target = (vdir / f"{episode_id}.mp4").resolve()
        if vdir not in target.parents or not target.exists():
            raise HTTPException(status_code=404, detail=f"Video not found: {episode_id}")
        return FileResponse(target, media_type="video/mp4")

    return app


def get_default_app() -> FastAPI:
    return create_app(
        store_dir=os.environ.get("PHYSICAL_AI_STORE_DIR", "output/local_store"),
        videos_dir=os.environ.get("PHYSICAL_AI_VIDEOS_DIR"),
    )
