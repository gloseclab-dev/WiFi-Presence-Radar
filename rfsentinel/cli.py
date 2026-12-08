"""Command-line interface and hardened Dark SOC real-time web dashboard for RFSentinel.

Zero third-party dependencies. Provides interactive CLI telemetry and a
production-grade local web UI protected against DNS rebinding.
"""

from __future__ import annotations

import argparse
import http.server
import json
import logging
import queue
import re
import socket
import sys
import threading
import time
from typing import Dict, List, Optional, Set

from . import __author__, __version__
from .alerts import AlertDispatcher
from .collector import RFCollector
from .dsp import DSPProcessor, DSPResult, RFState

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("rfsentinel")


# ---------------------------------------------------------------------------
# Terminal Display Formatting
# ---------------------------------------------------------------------------

def render_terminal_bar(result: DSPResult) -> str:
    """Render a dynamic ANSI progress meter and metrics for the console."""
    state_colors = {
        "CALIBRATING": "\033[94m",
        "STILL": "\033[92m",
        "SUBTLE": "\033[93m",
        "MOTION": "\033[91;1m",
    }
    reset_color = "\033[0m"
    color = state_colors.get(result.state, "")

    bar_width = 24
    score_pct = max(0.0, min(100.0, result.score))
    filled_len = int(bar_width * (score_pct / 100.0))
    # ASCII keeps the live display printable on Windows cp1252 consoles.
    bar = "#" * filled_len + "-" * (bar_width - filled_len)

    rssi_str = f"{result.rssi:.1f} dBm" if result.rssi is not None else "  N/A   "
    rtt_str = f"{result.rtt_ms:.2f} ms" if result.rtt_ms is not None else "  N/A   "
    state_badge = f"{color}[{result.state:^11}]{reset_color}"
    return (
        f"\r{state_badge} [{color}{bar}{reset_color}] "
        f"Score: {color}{score_pct:5.1f}%{reset_color} | "
        f"RSSI: {rssi_str} (std={result.rssi_std:.2f}) | "
        f"RTT: {rtt_str} (std={result.rtt_std:.2f})"
    )

# ---------------------------------------------------------------------------
# Dark SOC Embedded Web Dashboard (HTML5 + CSS + Canvas + SSE)
# ---------------------------------------------------------------------------

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>RFSentinel // RF Multipath Sensor Fusion SOC</title>
  <style>
    :root {
      --bg: #090d16;
      --card-bg: #111827;
      --card-border: #1e293b;
      --accent: #00f2ff;
      --accent-glow: rgba(0, 242, 255, 0.25);
      --text: #f1f5f9;
      --text-dim: #94a3b8;
      --state-cal: #3b82f6;
      --state-still: #10b981;
      --state-subtle: #f59e0b;
      --state-motion: #ef4444;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", monospace;
      padding: 24px;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }
    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      border-bottom: 1px solid var(--card-border);
      padding-bottom: 16px;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
    }
    .brand svg {
      width: 34px;
      height: 34px;
      filter: drop-shadow(0 0 8px var(--accent));
    }
    .brand h1 {
      font-size: 1.35rem;
      letter-spacing: 2px;
      text-transform: uppercase;
      font-weight: 800;
      color: #fff;
    }
    .brand span {
      color: var(--accent);
    }
    .version-tag {
      font-size: 0.75rem;
      background: #1e293b;
      padding: 4px 10px;
      border-radius: 999px;
      color: var(--text-dim);
      border: 1px solid #334155;
    }
    .state-banner {
      display: inline-block;
      padding: 6px 18px;
      border-radius: 6px;
      font-weight: 700;
      letter-spacing: 1.5px;
      font-size: 0.95rem;
      text-transform: uppercase;
      transition: all 0.25s ease;
      background: #1e293b;
      color: var(--text-dim);
    }
    .state-banner.CALIBRATING { background: rgba(59, 130, 246, 0.2); color: #60a5fa; border: 1px solid #3b82f6; }
    .state-banner.STILL { background: rgba(16, 185, 129, 0.2); color: #34d399; border: 1px solid #10b981; }
    .state-banner.SUBTLE { background: rgba(245, 158, 11, 0.2); color: #fbbf24; border: 1px solid #f59e0b; }
    .state-banner.MOTION { background: rgba(239, 68, 68, 0.25); color: #f87171; border: 1px solid #ef4444; box-shadow: 0 0 16px rgba(239, 68, 68, 0.4); animation: pulse 1s infinite alternate; }
    @keyframes pulse {
      from { box-shadow: 0 0 8px rgba(239, 68, 68, 0.3); }
      to { box-shadow: 0 0 24px rgba(239, 68, 68, 0.7); }
    }

    .telemetry-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 16px;
    }
    .card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 10px;
      padding: 16px 20px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      position: relative;
      overflow: hidden;
    }
    .card::before {
      content: "";
      position: absolute;
      top: 0; left: 0; right: 0; height: 2px;
      background: linear-gradient(90deg, transparent, var(--accent), transparent);
      opacity: 0.2;
    }
    .card-title {
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 1.2px;
      color: var(--text-dim);
    }
    .card-value {
      font-size: 2rem;
      font-weight: 700;
      color: #fff;
      font-variant-numeric: tabular-nums;
    }
    .card-sub {
      font-size: 0.8rem;
      color: var(--text-dim);
    }

    .visual-grid {
      display: grid;
      grid-template-columns: 320px 1fr;
      gap: 20px;
    }
    @media (max-width: 900px) {
      .visual-grid { grid-template-columns: 1fr; }
    }
    .panel {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 10px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .panel-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.85rem;
      font-weight: 600;
      letter-spacing: 1px;
      text-transform: uppercase;
      color: var(--text-dim);
    }
    canvas {
      width: 100%;
      display: block;
      border-radius: 6px;
      background: #060911;
    }
    #radarCanvas { height: 280px; }
    #waveformCanvas { height: 280px; }

    footer {
      margin-top: auto;
      border-top: 1px solid var(--card-border);
      padding-top: 14px;
      display: flex;
      justify-content: space-between;
      font-size: 0.75rem;
      color: var(--text-dim);
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <svg viewBox="0 0 100 100" fill="none" xmlns="http://www.w3.org/2000/svg">
        <circle cx="50" cy="50" r="45" stroke="#00f2ff" stroke-width="3" stroke-opacity="0.4"/>
        <circle cx="50" cy="50" r="30" stroke="#00f2ff" stroke-width="2" stroke-opacity="0.6"/>
        <circle cx="50" cy="50" r="15" stroke="#00f2ff" stroke-width="2" stroke-opacity="0.9"/>
        <path d="M50 5 L50 95 M5 50 L95 50" stroke="#00f2ff" stroke-width="1.5" stroke-opacity="0.3"/>
        <circle cx="50" cy="50" r="4" fill="#00f2ff"/>
      </svg>
      <div>
        <h1>RF<span>Sentinel</span></h1>
      </div>
      <span class="version-tag">v1.0.0 // ZERO-DEP</span>
    </div>
    <div id="stateBanner" class="state-banner CALIBRATING">CALIBRATING</div>
  </header>

  <div class="telemetry-grid">
    <div class="card">
      <div class="card-title">Motion Score</div>
      <div class="card-value" id="valScore">0.0<span style="font-size:1rem;color:var(--text-dim)">/100</span></div>
      <div class="card-sub" id="valRawScore">Raw Fused: 0.0</div>
    </div>
    <div class="card">
      <div class="card-title">Wi-Fi RSSI</div>
      <div class="card-value" id="valRssi">-- <span style="font-size:1rem;color:var(--text-dim)">dBm</span></div>
      <div class="card-sub" id="valRssiStd">Std dev: 0.00 | Base std dev: 0.00</div>
    </div>
    <div class="card">
      <div class="card-title">Gateway Micro-RTT</div>
      <div class="card-value" id="valRtt">-- <span style="font-size:1rem;color:var(--text-dim)">ms</span></div>
      <div class="card-sub" id="valRttStd">Std dev: 0.00 | Base std dev: 0.00</div>
    </div>
    <div class="card">
      <div class="card-title">Sensor Fusion Target</div>
      <div class="card-value" id="valGateway" style="font-size:1.4rem;padding-top:6px;">__GATEWAY_IP__</div>
      <div class="card-sub" id="valProbeInfo">Port 53 TCP Micro-RTT</div>
    </div>
  </div>

  <div class="visual-grid">
    <div class="panel">
      <div class="panel-header">
        <span>RF Spatial Scanner</span>
        <span id="sweepAngle">360°</span>
      </div>
      <canvas id="radarCanvas" width="300" height="280"></canvas>
    </div>
    <div class="panel">
      <div class="panel-header">
        <span>Live Multipath Jitter Oscilloscope</span>
        <span>65% RSSI + 35% RTT</span>
      </div>
      <canvas id="waveformCanvas" width="700" height="280"></canvas>
    </div>
  </div>

  <footer>
    <span>Protected by RFSentinel Multi-Path RF Sensor Engine (gloseclab-dev)</span>
    <span id="connStatus">SSE: Connecting...</span>
  </footer>

  <script>
    const scoreEl = document.getElementById('valScore');
    const rawScoreEl = document.getElementById('valRawScore');
    const rssiEl = document.getElementById('valRssi');
    const rssiStdEl = document.getElementById('valRssiStd');
    const rttEl = document.getElementById('valRtt');
    const rttStdEl = document.getElementById('valRttStd');
    const stateBanner = document.getElementById('stateBanner');
    const connStatus = document.getElementById('connStatus');

    const history = [];
    const maxHistory = 90;
    let currentScore = 0;
    let currentState = 'CALIBRATING';
    let sweepAngle = 0;

    // Connect to Server-Sent Events stream
    const evtSource = new EventSource('/stream');

    evtSource.onopen = () => {
      connStatus.textContent = 'SSE: Connected (127.0.0.1)';
      connStatus.style.color = '#34d399';
    };

    evtSource.onerror = () => {
      connStatus.textContent = 'SSE: Reconnecting...';
      connStatus.style.color = '#f87171';
    };

    evtSource.onmessage = (e) => {
      try {
        const d = JSON.parse(e.data);
        currentState = d.state;
        currentScore = d.score;

        stateBanner.textContent = d.state;
        stateBanner.className = 'state-banner ' + d.state;

        scoreEl.innerHTML = d.score.toFixed(1) + '<span style="font-size:1rem;color:var(--text-dim)">/100</span>';
        rawScoreEl.textContent = 'Raw Fused: ' + d.raw_score.toFixed(1);

        rssiEl.innerHTML = (d.rssi !== null ? d.rssi.toFixed(1) : '--') + '<span style="font-size:1rem;color:var(--text-dim)"> dBm</span>';
        rssiStdEl.textContent = 'Std dev: ' + d.rssi_std.toFixed(2) + ' | Base std dev: ' + d.base_rssi_std.toFixed(2);

        rttEl.innerHTML = (d.rtt_ms !== null ? d.rtt_ms.toFixed(2) : '--') + '<span style="font-size:1rem;color:var(--text-dim)"> ms</span>';
        rttStdEl.textContent = 'Std dev: ' + d.rtt_std.toFixed(2) + ' | Base std dev: ' + d.base_rtt_std.toFixed(2);

        history.push({
          score: d.score,
          state: d.state,
          rssiStd: d.rssi_std,
          rttStd: d.rtt_std
        });
        if (history.length > maxHistory) history.shift();
      } catch (err) {
        console.error(err);
      }
    };

    // Canvas 1: Radar Sweep
    const radarCanvas = document.getElementById('radarCanvas');
    const rCtx = radarCanvas.getContext('2d');

    function drawRadar() {
      const w = radarCanvas.width;
      const h = radarCanvas.height;
      const cx = w / 2;
      const cy = h / 2;
      const r = Math.min(cx, cy) - 16;

      rCtx.clearRect(0, 0, w, h);

      // Radar concentric rings
      rCtx.strokeStyle = 'rgba(0, 242, 255, 0.2)';
      rCtx.lineWidth = 1;
      for (let i = 1; i <= 3; i++) {
        rCtx.beginPath();
        rCtx.arc(cx, cy, (r / 3) * i, 0, Math.PI * 2);
        rCtx.stroke();
      }

      // Crosshairs
      rCtx.strokeStyle = 'rgba(0, 242, 255, 0.15)';
      rCtx.beginPath();
      rCtx.moveTo(cx - r, cy); rCtx.lineTo(cx + r, cy);
      rCtx.moveTo(cx, cy - r); rCtx.lineTo(cx, cy + r);
      rCtx.stroke();

      // Sweep line
      sweepAngle = (sweepAngle + 0.04) % (Math.PI * 2);
      const sweepX = cx + Math.cos(sweepAngle) * r;
      const sweepY = cy + Math.sin(sweepAngle) * r;

      const grad = rCtx.createRadialGradient(cx, cy, 2, cx, cy, r);
      grad.addColorStop(0, 'rgba(0, 242, 255, 0.35)');
      grad.addColorStop(1, 'rgba(0, 242, 255, 0)');

      rCtx.fillStyle = grad;
      rCtx.beginPath();
      rCtx.moveTo(cx, cy);
      rCtx.arc(cx, cy, r, sweepAngle - 0.45, sweepAngle);
      rCtx.closePath();
      rCtx.fill();

      rCtx.strokeStyle = '#00f2ff';
      rCtx.lineWidth = 2;
      rCtx.beginPath();
      rCtx.moveTo(cx, cy);
      rCtx.lineTo(sweepX, sweepY);
      rCtx.stroke();

      // Motion blips if motion detected
      if (currentState === 'MOTION' || currentState === 'SUBTLE') {
        const blipCount = currentState === 'MOTION' ? 4 : 2;
        rCtx.fillStyle = currentState === 'MOTION' ? '#ef4444' : '#f59e0b';
        rCtx.shadowColor = rCtx.fillStyle;
        rCtx.shadowBlur = 10;
        for (let b = 0; b < blipCount; b++) {
          const dist = (r * 0.45) + (b * 16);
          const angle = (sweepAngle - 0.3 - (b * 0.2) + Math.PI * 2) % (Math.PI * 2);
          const bx = cx + Math.cos(angle) * dist;
          const by = cy + Math.sin(angle) * dist;
          rCtx.beginPath();
          rCtx.arc(bx, by, 4, 0, Math.PI * 2);
          rCtx.fill();
        }
        rCtx.shadowBlur = 0;
      }

      requestAnimationFrame(drawRadar);
    }
    requestAnimationFrame(drawRadar);

    // Canvas 2: Live Multipath Jitter Oscilloscope
    const waveCanvas = document.getElementById('waveformCanvas');
    const wCtx = waveCanvas.getContext('2d');

    function drawWaveform() {
      const w = waveCanvas.width;
      const h = waveCanvas.height;

      wCtx.clearRect(0, 0, w, h);

      // Grid lines
      wCtx.strokeStyle = 'rgba(255, 255, 255, 0.05)';
      wCtx.lineWidth = 1;
      for (let y = 40; y < h; y += 40) {
        wCtx.beginPath();
        wCtx.moveTo(0, y);
        wCtx.lineTo(w, y);
        wCtx.stroke();
      }

      if (history.length < 2) {
        requestAnimationFrame(drawWaveform);
        return;
      }

      // Draw score area and path
      const step = w / (maxHistory - 1);

      wCtx.beginPath();
      for (let i = 0; i < history.length; i++) {
        const x = i * step;
        const norm = history[i].score / 100.0;
        const y = h - 20 - (norm * (h - 40));
        if (i === 0) wCtx.moveTo(x, y);
        else wCtx.lineTo(x, y);
      }

      // Stroke line
      wCtx.strokeStyle = '#00f2ff';
      wCtx.lineWidth = 2.5;
      wCtx.shadowColor = 'rgba(0, 242, 255, 0.6)';
      wCtx.shadowBlur = 8;
      wCtx.stroke();
      wCtx.shadowBlur = 0;

      requestAnimationFrame(drawWaveform);
    }
    requestAnimationFrame(drawWaveform);
  </script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Web Server & Anti-DNS-Rebinding Request Handler
# ---------------------------------------------------------------------------

class DashboardServer:
    """Thread-safe SSE event hub and hardened HTTP server."""

    def __init__(self, port: int = 8765, allowed_hosts: Optional[Set[str]] = None) -> None:
        self.port = port
        self.allowed_hosts = allowed_hosts or {
            "127.0.0.1",
            "localhost",
            f"127.0.0.1:{port}",
            f"localhost:{port}",
        }
        self.clients: Set[queue.Queue] = set()
        self._lock = threading.Lock()
        self.latest_result: Optional[DSPResult] = None
        self._httpd: Optional[http.server.ThreadingHTTPServer] = None

    def broadcast(self, result: DSPResult) -> None:
        """Push latest DSP result to all active SSE streaming clients."""
        with self._lock:
            self.latest_result = result
            payload = json.dumps({
                "state": result.state,
                "score": result.score,
                "raw_score": result.raw_score,
                "rssi": result.rssi,
                "rtt_ms": result.rtt_ms,
                "rssi_std": result.rssi_std,
                "rtt_std": result.rtt_std,
                "base_rssi_std": result.base_rssi_std,
                "base_rtt_std": result.base_rtt_std,
                "timestamp": result.timestamp,
            })
            dead_clients = set()
            for q in self.clients:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead_clients.add(q)
            self.clients.difference_update(dead_clients)

    def register_client(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=40)
        with self._lock:
            self.clients.add(q)
        return q

    def unregister_client(self, q: queue.Queue) -> None:
        with self._lock:
            self.clients.discard(q)

    def start(self) -> None:
        hub = self

        class HardenedHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                # Suppress verbose standard HTTP request console logging
                pass

            def validate_host_header(self) -> bool:
                """Anti-DNS Rebinding verification."""
                host = self.headers.get("Host", "").strip().lower()
                return host in hub.allowed_hosts

            def send_security_headers(self, content_type: str) -> None:
                self.send_header("Content-Type", content_type)
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                    "style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:;",
                )
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")

            def do_GET(self) -> None:
                if not self.validate_host_header():
                    self.send_response(400)
                    self.send_header("Content-Type", "text/plain")
                    self.end_headers()
                    self.wfile.write(b"400 Bad Request: Untrusted or invalid Host header.")
                    return

                # Route: Root Dashboard
                if self.path in ("/", "/index.html"):
                    data = DASHBOARD_HTML.replace("__GATEWAY_IP__", _RUNTIME_CFG["gateway"]).encode("utf-8")
                    self.send_response(200)
                    self.send_security_headers("text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                # Route: Server-Sent Events real-time stream
                if self.path == "/stream":
                    self.send_response(200)
                    self.send_security_headers("text/event-stream")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()

                    client_q = hub.register_client()
                    try:
                        # Initial state push
                        if hub.latest_result:
                            init_payload = json.dumps({
                                "state": hub.latest_result.state,
                                "score": hub.latest_result.score,
                                "raw_score": hub.latest_result.raw_score,
                                "rssi": hub.latest_result.rssi,
                                "rtt_ms": hub.latest_result.rtt_ms,
                                "rssi_std": hub.latest_result.rssi_std,
                                "rtt_std": hub.latest_result.rtt_std,
                                "base_rssi_std": hub.latest_result.base_rssi_std,
                                "base_rtt_std": hub.latest_result.base_rtt_std,
                                "timestamp": hub.latest_result.timestamp,
                            })
                            self.wfile.write(f"data: {init_payload}\n\n".encode("utf-8"))
                            self.wfile.flush()

                        while True:
                            try:
                                msg = client_q.get(timeout=2.0)
                                self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                                self.wfile.flush()
                            except queue.Empty:
                                # Keepalive comment
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    finally:
                        hub.unregister_client(client_q)
                    return

                # Route: Status JSON
                if self.path == "/api/status":
                    res = hub.latest_result
                    payload = {
                        "online": True,
                        "state": res.state if res else "INITIALIZING",
                        "score": res.score if res else 0.0,
                        "rssi": res.rssi if res else None,
                        "rtt_ms": res.rtt_ms if res else None,
                    }
                    data = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_security_headers("application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                # 404 fallback
                self.send_response(404)
                self.send_security_headers("text/plain")
                self.end_headers()
                self.wfile.write(b"404 Not Found")

        # Bind strictly to loopback 127.0.0.1
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), HardenedHandler)
        srv_thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="rfsentinel-web-server",
            daemon=True,
        )
        srv_thread.start()


# ---------------------------------------------------------------------------
# CLI Argument Parser & Main Lifecycle
# ---------------------------------------------------------------------------

_RUNTIME_CFG = {"gateway": "192.168.1.1"}


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="rfsentinel",
        description="RFSentinel: Zero-dependency passive indoor motion & presence detection via RF multipath sensor fusion.",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Launch hardened local Dark SOC live radar web UI on 127.0.0.1",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Local web dashboard port (default: 8765)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.25,
        help="Sensing probe interval in seconds (default: 0.25)",
    )
    parser.add_argument(
        "--calibrate-sec",
        type=float,
        default=8.0,
        help="Initial room baseline calibration duration in seconds (default: 8.0)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=45.0,
        help="Motion detection score trigger threshold 0-100 (default: 45.0)",
    )
    parser.add_argument(
        "--gateway",
        type=str,
        default=None,
        help="Manual default gateway IP override (auto-detected if omitted)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw telemetry as NDJSON lines to stdout",
    )
    parser.add_argument(
        "--telegram-token",
        type=str,
        default=None,
        help="Telegram Bot API token for motion alerts",
    )
    parser.add_argument(
        "--telegram-chat-id",
        type=str,
        default=None,
        help="Telegram chat ID for motion alerts",
    )
    parser.add_argument(
        "--webhook-url",
        type=str,
        default=None,
        help="HTTP/HTTPS webhook URL for motion alerts",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"RFSentinel {__version__} by {__author__}",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    # Initialize Hardware / Network Collector
    collector = RFCollector(gateway=args.gateway)
    _RUNTIME_CFG["gateway"] = collector.gateway
    logger.info("RF Gateway Target: %s", collector.gateway)

    # Calculate calibration sample count
    sample_interval = max(0.05, args.interval)
    cal_samples = max(8, int(args.calibrate_sec / sample_interval))

    # Initialize Digital Signal Processor
    dsp = DSPProcessor(
        window_size=16,
        calibrate_samples=cal_samples,
        motion_threshold=args.threshold,
        subtle_threshold=max(10.0, args.threshold * 0.4),
        ema_alpha=0.35,
    )

    # Initialize Alert Dispatcher
    alerter = AlertDispatcher(
        telegram_token=args.telegram_token,
        telegram_chat_id=args.telegram_chat_id,
        webhook_url=args.webhook_url,
        cooldown=30.0,
    )

    # Initialize Web Dashboard if requested
    dashboard: Optional[DashboardServer] = None
    if args.web:
        dashboard = DashboardServer(port=args.port)
        dashboard.start()
        logger.info("Dark SOC Web UI active at http://127.0.0.1:%d/", args.port)

    if not args.json:
        print("===================================================================")
        print(f" RFSentinel v{__version__} - Zero-Dependency RF Multipath Sensor")
        print(f" Target Gateway: {collector.gateway} | Calibrating: {args.calibrate_sec:.1f}s")
        if args.web:
            print(f" Live Web Radar: http://127.0.0.1:{args.port}/")
        print("===================================================================")

    try:
        while True:
            t_loop_start = time.perf_counter()

            # 1. Collect telemetry
            metric = collector.collect()

            # 2. Process via DSP Engine
            result = dsp.update(
                rssi=metric.rssi,
                rtt_ms=metric.rtt_ms,
                timestamp=metric.timestamp,
            )

            # 3. Check and dispatch alerts if state is MOTION
            alerter.process(result)

            # 4. Web stream broadcast
            if dashboard:
                dashboard.broadcast(result)

            # 5. Output rendering
            if args.json:
                sys.stdout.write(json.dumps({
                    "state": result.state,
                    "score": result.score,
                    "rssi": result.rssi,
                    "rtt_ms": result.rtt_ms,
                    "rssi_std": result.rssi_std,
                    "rtt_std": result.rtt_std,
                    "base_rssi_std": result.base_rssi_std,
                    "base_rtt_std": result.base_rtt_std,
                    "timestamp": result.timestamp,
                }) + "\n")
                sys.stdout.flush()
            else:
                sys.stdout.write(render_terminal_bar(result))
                sys.stdout.flush()

            # Maintain stable cadence
            elapsed = time.perf_counter() - t_loop_start
            sleep_time = max(0.0, sample_interval - elapsed)
            time.sleep(sleep_time)

    except KeyboardInterrupt:
        if not args.json:
            print("\n[+] RFSentinel shutdown gracefully.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
