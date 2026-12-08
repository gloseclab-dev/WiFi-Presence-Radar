"""Optional Telegram and JSON webhook notification dispatcher.

Dispatches security notifications asynchronously with configurable cooldown
using only the Python standard library (urllib.request).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Optional

from .dsp import DSPResult

logger = logging.getLogger("rfsentinel.alerts")


class AlertDispatcher:
    """Non-blocking alert notifier supporting Telegram and HTTP webhooks."""

    def __init__(
        self,
        telegram_token: Optional[str] = None,
        telegram_chat_id: Optional[str] = None,
        webhook_url: Optional[str] = None,
        cooldown: float = 30.0,
        request_timeout: float = 6.0,
    ) -> None:
        self.telegram_token = telegram_token.strip() if telegram_token else None
        self.telegram_chat_id = telegram_chat_id.strip() if telegram_chat_id else None
        self.webhook_url = webhook_url.strip() if webhook_url else None
        self.cooldown = cooldown
        self.request_timeout = request_timeout

        self._last_alert_time: float = 0.0
        self._lock = threading.Lock()
        self._alert_count: int = 0

    @property
    def is_configured(self) -> bool:
        """Returns True if at least one alert target is enabled."""
        has_telegram = bool(self.telegram_token and self.telegram_chat_id)
        has_webhook = bool(self.webhook_url)
        return has_telegram or has_webhook

    @property
    def last_alert_time(self) -> float:
        return self._last_alert_time

    @property
    def alert_count(self) -> int:
        return self._alert_count

    def process(self, result: DSPResult) -> bool:
        """Evaluate DSPResult and dispatch alert if state is MOTION and cooldown expired."""
        if not self.is_configured:
            return False

        if result.state != "MOTION":
            return False

        now = time.time()
        with self._lock:
            if now - self._last_alert_time < self.cooldown:
                return False
            self._last_alert_time = now
            self._alert_count += 1

        # Dispatch asynchronously in background thread so sensor loop never blocks
        worker = threading.Thread(
            target=self._dispatch_all,
            args=(result,),
            name="rfsentinel-alert-worker",
            daemon=True,
        )
        worker.start()
        return True

    def _dispatch_all(self, result: DSPResult) -> None:
        """Execute notifications across all configured channels."""
        if self.telegram_token and self.telegram_chat_id:
            self.send_telegram(result)

        if self.webhook_url:
            self.send_webhook(result)

    def send_telegram(self, result: DSPResult) -> bool:
        """Send formatted alert message via Telegram Bot API."""
        if not self.telegram_token or not self.telegram_chat_id:
            return False

        url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
        text = (
            f"🚨 *RFSentinel: Motion Detected*\n\n"
            f"• *State:* `{result.state}`\n"
            f"• *Motion Score:* `{result.score:.1f}/100`\n"
            f"• *Wi-Fi RSSI:* `{result.rssi:.1f} dBm`\n"
            f"• *Micro-RTT:* `{result.rtt_ms:.2f} ms`\n"
            f"• *RSSI StdDev:* `{result.rssi_std:.3f}` (Base: `{result.base_rssi_std:.3f}`)\n"
            f"• *Timestamp:* `{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(result.timestamp))}`"
        )
        payload = {
            "chat_id": self.telegram_chat_id,
            "text": text,
            "parse_mode": "Markdown",
        }

        return self._post_json(url, payload)

    def send_webhook(self, result: DSPResult) -> bool:
        """Send JSON alert payload to external webhook URL."""
        if not self.webhook_url:
            return False

        payload = {
            "event": "rf_motion_detected",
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
        }

        return self._post_json(self.webhook_url, payload)

    def _post_json(self, url: str, payload: dict) -> bool:
        """Execute HTTP POST with JSON body via urllib.request."""
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "RFSentinel/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.request_timeout) as resp:
                status_code = resp.getcode()
                return 200 <= status_code < 300
        except urllib.error.HTTPError as e:
            logger.warning("Alert POST failed to %s: HTTP %s - %s", url, e.code, e.reason)
            return False
        except Exception as e:
            logger.warning("Alert network error to %s: %s", url, e)
            return False
