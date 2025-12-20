import asyncio
import os
import sys
from pathlib import Path

# CRITICAL: Set event loop policy FIRST, before any other imports
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import uvicorn
from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnect

from testing_agent.agent import Agent
from testing_agent.observability.metrics import MetricsStore


def create_app() -> FastAPI:
    app = FastAPI(title="Web Testing Agent")

    root_dir = Path(__file__).resolve().parent
    static_dir = root_dir / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    artifacts_dir = Path(os.environ.get("ARTIFACTS_DIR", "artifacts")).resolve()
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/artifacts", StaticFiles(directory=artifacts_dir), name="artifacts")

    metrics = MetricsStore(path=artifacts_dir / "metrics.jsonl")
    agent = Agent(artifacts_dir=artifacts_dir, metrics=metrics)

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse((static_dir / "index.html").read_text(encoding="utf-8"))

    @app.get("/api/metrics")
    def get_metrics(session_id: str | None = None):
        return metrics.summary(session_id=session_id)

    @app.get("/metrics", response_class=HTMLResponse)
    def metrics_dashboard() -> HTMLResponse:
        html = """
<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Metrics</title>
    <style>
      body { font-family: system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial; padding: 18px; }
      code { background: #f3f4f6; padding: 2px 6px; border-radius: 6px; }
      table { border-collapse: collapse; width: 100%; margin-top: 12px; }
      th, td { border: 1px solid #e5e7eb; padding: 8px; text-align: left; font-size: 13px; }
      th { background: #f9fafb; }
      .muted { color: #6b7280; font-size: 13px; }
    </style>
  </head>
  <body>
    <h2>Agent Metrics</h2>
    <div class="muted">This is a simple custom dashboard (per the PDF requirement). For per-session metrics, copy the <code>session_id</code> shown in the main UI and add <code>?session_id=...</code>.</div>
    <div id="summary" class="muted" style="margin-top: 10px;"></div>
    <table>
      <thead><tr><th>Phase</th><th>Duration (ms)</th><th>Tokens</th><th>Model</th></tr></thead>
      <tbody id="rows"></tbody>
    </table>
    <script>
      const params = new URLSearchParams(location.search);
      const sessionId = params.get('session_id');
      const url = sessionId ? `/api/metrics?session_id=${encodeURIComponent(sessionId)}` : '/api/metrics';
      async function refresh() {
        const res = await fetch(url);
        const m = await res.json();
        const avgRt = m.avg_response_time_ms == null ? '—' : Math.round(m.avg_response_time_ms);
        const avgTok = m.avg_tokens_total == null ? '—' : Math.round(m.avg_tokens_total);
        document.getElementById('summary').textContent = `iterations=${m.iterations}  avg_response_time_ms=${avgRt}  avg_tokens=${avgTok}`;
        const tbody = document.getElementById('rows');
        tbody.innerHTML = '';
        (m.recent || []).slice().reverse().forEach(r => {
          const tr = document.createElement('tr');
          tr.innerHTML = `<td>${r.phase || ''}</td><td>${r.duration_ms == null ? '' : Math.round(r.duration_ms)}</td><td>${r.tokens_total == null ? '' : r.tokens_total}</td><td>${r.model || ''}</td>`;
          tbody.appendChild(tr);
        });
      }
      refresh();
      setInterval(refresh, 1500);
    </script>
  </body>
</html>
"""
        return HTMLResponse(html)

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        session_id = agent.new_session()
        await websocket.send_json({"type": "session", "session_id": session_id})

        try:
            while True:
                msg = await websocket.receive_json()
                response = await agent.handle(ws_send=websocket.send_json, session_id=session_id, msg=msg)
                if response is not None:
                    await websocket.send_json(response)
        except WebSocketDisconnect:
            pass
        finally:
            await agent.close_session(session_id)

    return app


def run() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("testing_agent.server:create_app", factory=True, host=host, port=port, reload=False)
