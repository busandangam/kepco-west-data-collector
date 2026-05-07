"""
서부발전 데이터 수집기 - 원격 제어 웹서버
실행: python remote_control_server.py
접속: http://localhost:8000  또는 ngrok으로 외부 공개 가능

엔드포인트:
  GET  /              — 웹 UI (브라우저)
  POST /run           — 수집 시작
  GET  /jobs          — 전체 작업 목록
  GET  /jobs/{job_id} — 특정 작업 상태 및 로그
  GET  /files         — 생성된 CSV 파일 목록
  GET  /files/{name}  — CSV 파일 다운로드
"""

import asyncio
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

# ── 설정 ──────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent
SCRIPT_PATH = SCRIPT_DIR / "kepco_west_data_collector.py"
OUTPUT_DIR = SCRIPT_DIR / "output_data"
PYTHON = sys.executable

# ── 상태 저장소 (메모리) ──────────────────────────────
jobs: dict[str, dict] = {}

app = FastAPI(title="서부발전 데이터 수집 원격제어", version="1.0")


# ── 요청 모델 ─────────────────────────────────────────
class RunRequest(BaseModel):
    mode: Literal["test", "full"] = "test"
    targets: str = "gen,fuel"          # 콤마구분: gen,fuel,atmos,airkorea,asos
    start: str | None = None           # YYYYMM 또는 YYYYMMDD
    end: str | None = None


# ── 백그라운드 실행 함수 ──────────────────────────────
def _run_script(job_id: str, req: RunRequest):
    jobs[job_id]["status"] = "running"
    jobs[job_id]["started_at"] = datetime.now().isoformat()

    cmd = [PYTHON, str(SCRIPT_PATH), "--mode", req.mode, "--targets", req.targets]
    if req.start:
        cmd += ["--start", req.start]
    if req.end:
        cmd += ["--end", req.end]

    jobs[job_id]["command"] = " ".join(cmd)

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(SCRIPT_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        out_lines = []
        for line in iter(proc.stdout.readline, ""):
            out_lines.append(line.rstrip())
            jobs[job_id]["log"] = "\n".join(out_lines)

        proc.wait()
        jobs[job_id]["returncode"] = proc.returncode
        jobs[job_id]["status"] = "done" if proc.returncode == 0 else "error"
    except Exception as exc:
        jobs[job_id]["status"] = "error"
        jobs[job_id]["log"] = str(exc)
    finally:
        jobs[job_id]["finished_at"] = datetime.now().isoformat()


# ── API 엔드포인트 ────────────────────────────────────

@app.post("/run", summary="수집 시작")
async def run_collection(req: RunRequest, background_tasks: BackgroundTasks):
    job_id = str(uuid.uuid4())[:8]
    jobs[job_id] = {
        "id": job_id,
        "status": "queued",
        "mode": req.mode,
        "targets": req.targets,
        "start": req.start,
        "end": req.end,
        "created_at": datetime.now().isoformat(),
        "log": "",
    }
    background_tasks.add_task(_run_script, job_id, req)
    return {"job_id": job_id, "status": "queued", "message": "수집이 시작되었습니다."}


@app.get("/jobs", summary="전체 작업 목록")
async def list_jobs():
    return sorted(jobs.values(), key=lambda j: j["created_at"], reverse=True)


@app.get("/jobs/{job_id}", summary="작업 상태 및 로그")
async def get_job(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, f"job_id '{job_id}' 를 찾을 수 없습니다.")
    return jobs[job_id]


@app.get("/files", summary="CSV 파일 목록")
async def list_files():
    OUTPUT_DIR.mkdir(exist_ok=True)
    files = []
    for f in sorted(OUTPUT_DIR.glob("*.csv")):
        stat = f.stat()
        files.append({
            "name": f.name,
            "size_kb": round(stat.st_size / 1024, 1),
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        })
    return files


@app.get("/files/{filename}", summary="CSV 파일 다운로드")
async def download_file(filename: str):
    path = OUTPUT_DIR / filename
    if not path.exists() or not path.suffix == ".csv":
        raise HTTPException(404, "파일을 찾을 수 없습니다.")
    return FileResponse(path, media_type="text/csv", filename=filename)


# ── 웹 UI ────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def ui():
    return """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>서부발전 데이터 수집 제어판</title>
<style>
  body{font-family:system-ui,sans-serif;max-width:860px;margin:40px auto;padding:0 20px;background:#f5f5f5}
  h1{color:#1a3a6b;border-bottom:3px solid #1a3a6b;padding-bottom:8px}
  h2{color:#333;margin-top:32px}
  .card{background:#fff;border-radius:8px;padding:20px;box-shadow:0 2px 8px #0002;margin-bottom:20px}
  label{display:block;font-weight:600;margin-bottom:4px;color:#555}
  select,input{width:100%;padding:8px;border:1px solid #ccc;border-radius:4px;box-sizing:border-box;margin-bottom:12px}
  .row{display:grid;grid-template-columns:1fr 1fr;gap:16px}
  button{background:#1a3a6b;color:#fff;border:none;padding:10px 24px;border-radius:4px;cursor:pointer;font-size:15px}
  button:hover{background:#2a5ab0}
  #result{margin-top:16px;padding:12px;border-radius:4px;display:none}
  .ok{background:#e6f4ea;border-left:4px solid #34a853}
  .err{background:#fce8e6;border-left:4px solid #ea4335}
  pre{background:#1e1e2e;color:#cdd6f4;padding:16px;border-radius:6px;overflow:auto;max-height:400px;white-space:pre-wrap;font-size:13px}
  table{width:100%;border-collapse:collapse}
  th,td{padding:8px 12px;text-align:left;border-bottom:1px solid #eee}
  th{background:#f0f4ff;font-weight:600}
  .badge{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px}
  .done{background:#e6f4ea;color:#137333}
  .running{background:#fff3e0;color:#b05c00}
  .error{background:#fce8e6;color:#c0392b}
  .queued{background:#e8eaf6;color:#3949ab}
  a{color:#1a3a6b;text-decoration:none}
  a:hover{text-decoration:underline}
</style>
</head>
<body>
<h1>⚡ 서부발전 데이터 수집 제어판</h1>

<div class="card">
  <h2 style="margin-top:0">수집 실행</h2>
  <div class="row">
    <div>
      <label>모드</label>
      <select id="mode">
        <option value="test">test — 최근 30일 (빠름)</option>
        <option value="full">full — 지정 기간 전체</option>
      </select>
    </div>
    <div>
      <label>수집 대상 (콤마구분)</label>
      <input id="targets" value="gen,fuel" placeholder="gen,fuel,atmos,airkorea,asos">
    </div>
  </div>
  <div class="row" id="dateRow" style="display:none">
    <div>
      <label>시작 (YYYYMM)</label>
      <input id="start" placeholder="202201">
    </div>
    <div>
      <label>종료 (YYYYMM)</label>
      <input id="end" placeholder="202412">
    </div>
  </div>
  <button onclick="startJob()">▶ 수집 시작</button>
  <div id="result"></div>
</div>

<div class="card">
  <h2 style="margin-top:0">작업 목록 <button style="font-size:13px;padding:4px 12px;float:right" onclick="loadJobs()">새로고침</button></h2>
  <table id="jobTable"><tr><th>ID</th><th>상태</th><th>모드</th><th>대상</th><th>시작시각</th><th>로그</th></tr></table>
</div>

<div class="card">
  <h2 style="margin-top:0">생성된 CSV 파일 <button style="font-size:13px;padding:4px 12px;float:right" onclick="loadFiles()">새로고침</button></h2>
  <table id="fileTable"><tr><th>파일명</th><th>크기(KB)</th><th>수정일시</th><th>다운로드</th></tr></table>
</div>

<pre id="logBox" style="display:none"></pre>

<script>
document.getElementById('mode').addEventListener('change', e => {
  document.getElementById('dateRow').style.display = e.target.value === 'full' ? 'grid' : 'none';
});

async function startJob() {
  const body = {
    mode: document.getElementById('mode').value,
    targets: document.getElementById('targets').value,
    start: document.getElementById('start').value || null,
    end: document.getElementById('end').value || null,
  };
  const res = await fetch('/run', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const data = await res.json();
  const el = document.getElementById('result');
  el.style.display = 'block';
  el.className = res.ok ? 'ok' : 'err';
  el.innerHTML = res.ok
    ? `✅ 작업 시작됨 — job_id: <strong>${data.job_id}</strong>`
    : `❌ 오류: ${JSON.stringify(data)}`;
  if (res.ok) { setTimeout(loadJobs, 1000); pollJob(data.job_id); }
}

async function pollJob(id) {
  const res = await fetch('/jobs/' + id);
  const data = await res.json();
  showLog(data);
  if (data.status === 'running' || data.status === 'queued') setTimeout(() => pollJob(id), 2000);
  else loadJobs();
}

function showLog(data) {
  const box = document.getElementById('logBox');
  box.style.display = 'block';
  box.textContent = '[ ' + data.id + ' | ' + data.status + ' ]\n' + (data.log || '(대기 중...)');
  box.scrollTop = box.scrollHeight;
}

async function loadJobs() {
  const jobs = await (await fetch('/jobs')).json();
  const t = document.getElementById('jobTable');
  t.innerHTML = '<tr><th>ID</th><th>상태</th><th>모드</th><th>대상</th><th>시작시각</th><th>로그</th></tr>';
  for (const j of jobs) {
    const cls = {done:'done',running:'running',error:'error',queued:'queued'}[j.status] || '';
    t.innerHTML += `<tr>
      <td><code>${j.id}</code></td>
      <td><span class="badge ${cls}">${j.status}</span></td>
      <td>${j.mode}</td>
      <td>${j.targets}</td>
      <td>${(j.started_at || j.created_at || '').replace('T',' ').slice(0,19)}</td>
      <td><a href="#" onclick="fetchLog('${j.id}');return false">보기</a></td>
    </tr>`;
  }
}

async function fetchLog(id) {
  const data = await (await fetch('/jobs/' + id)).json();
  showLog(data);
}

async function loadFiles() {
  const files = await (await fetch('/files')).json();
  const t = document.getElementById('fileTable');
  t.innerHTML = '<tr><th>파일명</th><th>크기(KB)</th><th>수정일시</th><th>다운로드</th></tr>';
  for (const f of files) {
    t.innerHTML += `<tr>
      <td>${f.name}</td>
      <td>${f.size_kb}</td>
      <td>${f.modified.replace('T',' ').slice(0,19)}</td>
      <td><a href="/files/${encodeURIComponent(f.name)}" download>⬇ 다운로드</a></td>
    </tr>`;
  }
}

loadJobs(); loadFiles();
</script>
</body>
</html>"""


if __name__ == "__main__":
    import uvicorn
    print("=" * 55)
    print("서부발전 데이터 수집 원격제어 서버 시작")
    print("  로컬 접속: http://localhost:8000")
    print("  외부 공개: ngrok http 8000  (별도 설치 필요)")
    print("  API 문서:  http://localhost:8000/docs")
    print("=" * 55)
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=False)
