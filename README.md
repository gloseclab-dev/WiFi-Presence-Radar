<p align="center">
  <img src="assets/logo.svg" alt="RFSentinel — Zero-Dependency Passive Wi-Fi Multipath Motion Radar" width="800">
</p>

<p align="center">
  <a href="https://www.python.org/"><img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white"></a>
  <img alt="Zero dependencies" src="https://img.shields.io/badge/dependencies-zero-00f2ff">
  <img alt="Linux and Windows" src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-334155">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-green.svg"></a>
</p>

## Overview

RFSentinel is a zero-dependency, passive indoor Wi-Fi motion and presence radar. It uses standard laptop Wi-Fi hardware to combine operating-system RSSI variance with gateway TCP micro-RTT jitter to detect human movement through walls—without cameras, ESP32/CSI hardware, or Monitor Mode. RSSI availability depends on the operating system, adapter, and driver; results may be less informative when either measurement is unavailable. RFSentinel reports environmental motion changes and does not identify individuals or count people precisely.

- **Dual-Stream RF Sensor Fusion:** Combines RSSI variance (65%) and gateway TCP micro-RTT jitter (35%), with EMA smoothing.
- **Adaptive Baseline Calibration:** Learns the still-room baseline at startup and scores changes relative to it.
- **Loopback-Hardened Dark SOC Dashboard:** Serves the live dashboard on `127.0.0.1` with server-sent events (SSE).
- **Zero-Dependency Webhook/Telegram Alerts:** Sends optional motion alerts without third-party Python packages.

## Screenshots

### Dark SOC dashboard

<p align="center"><img src="assets/dashboard-preview.svg" alt="RFSentinel Dark SOC dashboard preview" width="100%"></p>

### Terminal telemetry

<p align="center"><img src="assets/cli-preview.svg" alt="RFSentinel terminal telemetry preview" width="860"></p>

## Architecture

```mermaid
flowchart LR
    A[RF Collectors<br/>(OS RSSI + Gateway TCP Micro-RTT)] --> B[DSP & Sensor Fusion Engine<br/>(65% RSSI Std + 35% RTT Jitter + EMA)]
    B --> C[Baseline Calibrator & Classifier<br/>(STILL / MOTION)]
    C --> D[Hardened Dark SOC UI<br/>(127.0.0.1 + SSE)]
    C --> E[Terminal Live Telemetry<br/>(ASCII & JSON)]
    C --> F[Alert Dispatcher<br/>(Telegram & Webhook)]
```

## Installation

```bash
git clone https://github.com/gloseclab-dev/WiFi-Presence-Radar.git
cd WiFi-Presence-Radar
pip install -e .
```

Requires Python 3.9 or newer.

## Common Workflows

```bash
# Launch the loopback-only Dark SOC web UI
rfsentinel --web

# Run headless terminal motion detection with a 10-second baseline
rfsentinel --threshold 2.2 --calibrate-sec 10

# Stream newline-delimited JSON telemetry
rfsentinel --json

# Send Telegram alerts (keep credentials private)
rfsentinel --telegram-token "YOUR_BOT_TOKEN" --telegram-chat-id "YOUR_CHAT_ID"
```

## CLI flags

| Flag | Default | Description |
| --- | --- | --- |
| `--web` | Off | Start the local web dashboard on `127.0.0.1`. |
| `--port PORT` | `8765` | Dashboard listening port. |
| `--interval SECONDS` | `0.25` | Time between sensing probes. |
| `--calibrate-sec SECONDS` | `8.0` | Duration used to gather the initial baseline. |
| `--threshold SCORE` | `45.0` | Motion score threshold from 0 to 100. |
| `--gateway IP` | Auto-detected | Override the detected default gateway. |
| `--json` | Off | Print telemetry as NDJSON instead of the terminal bar. |
| `--telegram-token TOKEN` | Unset | Telegram bot token for motion alerts. |
| `--telegram-chat-id ID` | Unset | Destination Telegram chat ID. |
| `--webhook-url URL` | Unset | HTTP or HTTPS JSON webhook for motion alerts. |

## Authorized Use / Scope Disclaimer

Use RFSentinel only on networks and in spaces where you have permission to collect network telemetry. Follow local laws, network policies, and the expectations of other people in the space. RFSentinel observes changes in radio and network measurements; it does not identify individuals.

## License

MIT. See [LICENSE](LICENSE).
