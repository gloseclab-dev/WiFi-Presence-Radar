<p align="center">
  <img src="assets/logo.svg" alt="RFSentinel — Zero-Dependency Passive Wi-Fi Multipath Motion Radar" width="800">
</p>

<p align="center">
  <a href="https://www.python.org/"><img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white"></a>
  <img alt="Zero dependencies" src="https://img.shields.io/badge/dependencies-zero-00f2ff">
  <img alt="Linux and Windows" src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-334155">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-green.svg"></a>
</p>

# RFSentinel

RFSentinel is a zero-dependency Python tool for observing motion-related changes in a Wi-Fi environment. It combines changes in Wi-Fi received signal strength (RSSI) with small changes in the time needed to open a TCP connection to the local gateway on port 53. It provides a terminal display, an optional local dashboard, and optional Telegram or webhook alerts.

## How passive RF sensing works

Wi-Fi signals reflect and scatter from walls, furniture, and people. Movement changes the paths and interference patterns, which can appear as fluctuations in the signal strength measured by the Wi-Fi adapter. RFSentinel tracks RSSI variation and gateway TCP micro-RTT jitter, compares both with a short still-room baseline, combines their excess variance with **65% RSSI and 35% RTT weighting**, and applies exponential moving average (EMA) smoothing before classifying the result as `STILL`, `SUBTLE`, or `MOTION`.

This is an indirect environmental motion indicator, not a camera or a precise people counter. It needs no camera, ESP32, Wi-Fi monitor mode, or third-party Python packages. RSSI availability depends on the operating system, adapter, and driver; if one metric is unavailable, results may be less informative.

## Screenshots

### Live dashboard preview

<p align="center"><img src="assets/dashboard-preview.svg" alt="RFSentinel Dark SOC dashboard preview with live-style telemetry cards, radar sweep, and cyan waveform" width="100%"></p>

The dashboard visual is a vector preview of the embedded UI. A live PNG capture could not be produced here because Edge headless exits during GPU startup in this environment.

### Terminal preview

<p align="center"><img src="assets/cli-preview.svg" alt="RFSentinel terminal preview with startup banner, gateway, STILL and MOTION states, score, RSSI, and RTT" width="860"></p>

## Quick start

Requires Python 3.9 or newer. Clone the repository and run it directly:

```bash
git clone https://github.com/gloseclab-dev/WiFi-Presence-Radar.git
cd WiFi-Presence-Radar
python -m rfsentinel.cli --calibrate-sec 8
```

Start the local live dashboard:

```bash
python -m rfsentinel.cli --web
```

Then open <http://127.0.0.1:8765>. The server binds to loopback. For newline-delimited JSON telemetry, use `--json`.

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

## Telegram alerts

Create a bot with Telegram's BotFather, start a chat with it, and obtain the chat ID. Keep the token private. Pass both values when launching RFSentinel:

```bash
python -m rfsentinel.cli --web \
  --telegram-token "YOUR_BOT_TOKEN" \
  --telegram-chat-id "YOUR_CHAT_ID"
```

Motion notifications are sent asynchronously with a 30-second cooldown. Avoid placing real tokens in shell history or sharing them in screenshots.

## Project structure

```text
WiFi-Presence-Radar/
├── assets/
│   ├── cli-preview.svg
│   ├── dashboard-preview.svg
│   └── logo.svg
├── rfsentinel/
│   ├── alerts.py       # Telegram and webhook delivery
│   ├── cli.py          # CLI and embedded local dashboard
│   ├── collector.py    # RSSI and gateway RTT collection
│   └── dsp.py          # Baseline, fusion, smoothing, states
├── tests/
│   ├── test_collector.py
│   └── test_dsp.py
├── LICENSE
└── pyproject.toml
```

## Authorized use

Use RFSentinel only on networks and in spaces where you have permission to collect network telemetry. Follow local laws, network policies, and the expectations of other people in the space. The tool observes changes in radio and network measurements; it does not identify individuals.

## License

MIT. See [LICENSE](LICENSE).
