"""Cross-platform Wi-Fi RSSI and gateway micro-RTT collector.

Uses only the Python standard library. Extracts Wi-Fi signal metrics
(dBm) and conducts high-resolution gateway TCP micro-RTT probes to sense
physical multipath scattering and RF environment perturbations.
"""

from __future__ import annotations

import os
import re
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class RFMetric:
    """Instantaneous RF telemetry snapshot."""
    timestamp: float
    rssi: Optional[float]    # in dBm (e.g. -55.0 dBm)
    rtt_ms: Optional[float]  # in milliseconds (e.g. 1.42 ms)
    gateway: str             # target gateway IP probed
    interface: str           # detected interface or platform tag


class RFCollector:
    """Cross-platform Wi-Fi and network micro-probe collector."""

    def __init__(
        self,
        gateway: Optional[str] = None,
        probe_port: int = 53,
        probe_timeout: float = 0.20,
    ) -> None:
        self.probe_port = probe_port
        self.probe_timeout = probe_timeout
        self.gateway = gateway or self.detect_gateway()

    @staticmethod
    def detect_gateway(fallback: str = "192.168.1.1") -> str:
        """Auto-detect default network gateway on Linux or Windows."""
        # 1. Linux /proc/net/route inspection
        if sys.platform.startswith("linux") and os.path.exists("/proc/net/route"):
            try:
                with open("/proc/net/route", "r", encoding="ascii") as f:
                    for line in f:
                        fields = line.strip().split()
                        # Destination == "00000000" signifies default route
                        if len(fields) >= 3 and fields[1] == "00000000":
                            gw_hex = fields[2]
                            gw_ip = socket.inet_ntoa(struct.pack("<L", int(gw_hex, 16)))
                            if gw_ip != "0.0.0.0":
                                return gw_ip
            except Exception:
                pass

        # 2. Windows route print 0.0.0.0 inspection
        if sys.platform == "win32":
            try:
                cmd = ["route", "print", "0.0.0.0"]
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                )
                if proc.stdout:
                    # Windows route print format:
                    # Network Destination Netmask Gateway Interface Metric
                    # 0.0.0.0 0.0.0.0 192.168.1.1 192.168.1.50 25
                    match = re.search(
                        r"0\.0\.0\.0\s+0\.0\.0\.0\s+([0-9]{1,3}(?:\.[0-9]{1,3}){3})",
                        proc.stdout,
                    )
                    if match:
                        candidate = match.group(1)
                        if candidate != "0.0.0.0":
                            return candidate
            except Exception:
                pass

        # 3. Darwin / BSD / generic fallback route via UDP connect probe
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                # Does not send actual traffic, but queries routing table
                s.connect(("8.8.8.8", 80))
                local_ip = s.getsockname()[0]
                # Default subnet heuristic: replace last octet with .1
                octets = local_ip.split(".")
                if len(octets) == 4:
                    return f"{octets[0]}.{octets[1]}.{octets[2]}.1"
        except Exception:
            pass

        return fallback

    def read_rssi_linux(self, proc_path: str = "/proc/net/wireless") -> Optional[float]:
        """Parse Linux /proc/net/wireless directly for dBm signal strength."""
        if not os.path.exists(proc_path):
            return None
        try:
            with open(proc_path, "r", encoding="ascii") as f:
                lines = f.readlines()
            for line in lines:
                if ":" in line:
                    parts = line.split()
                    if len(parts) >= 4:
                        # parts[0]: iface:, parts[1]: status, parts[2]: link, parts[3]: level
                        raw_level = parts[3].rstrip(".")
                        level = float(raw_level)
                        # Check whether kernel reported negative dBm or positive quality
                        if level > 0 and level <= 100:
                            # Convert 0-100% to dBm approximate (-100 to -50 dBm)
                            return (level / 2.0) - 100.0
                        return level
        except Exception:
            return None
        return None

    def read_rssi_windows(self) -> Optional[float]:
        """Parse netsh wlan show interfaces on Windows."""
        try:
            cmd = ["netsh", "wlan", "show", "interfaces"]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            return self.parse_windows_netsh(proc.stdout)
        except Exception:
            return None

    @staticmethod
    def parse_windows_netsh(output: str) -> Optional[float]:
        """Language-independent percentage regex parser for netsh output."""
        if not output:
            return None
        # Matches ': 85%' or ': 100 %' across localized Windows editions
        match = re.search(r":\s*(\d+)\s*%", output)
        if match:
            pct = float(match.group(1))
            # Standard conversion: 0% -> -100 dBm, 100% -> -50 dBm
            return (pct / 2.0) - 100.0
        return None

    def read_rssi_darwin(self) -> Optional[float]:
        """Parse macOS airport command for RSSI."""
        airport_bin = (
            "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport"
        )
        if os.path.exists(airport_bin):
            try:
                proc = subprocess.run(
                    [airport_bin, "-I"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                )
                match = re.search(r"agrCtlRSSI:\s*(-?\d+)", proc.stdout)
                if match:
                    return float(match.group(1))
            except Exception:
                pass
        return None

    def read_rssi(self) -> Optional[float]:
        """Read Wi-Fi RSSI in dBm depending on host operating system."""
        if sys.platform.startswith("linux"):
            val = self.read_rssi_linux()
            if val is not None:
                return val
        elif sys.platform == "win32":
            val = self.read_rssi_windows()
            if val is not None:
                return val
        elif sys.platform == "darwin":
            val = self.read_rssi_darwin()
            if val is not None:
                return val
        return None

    def measure_rtt(self, target_ip: Optional[str] = None) -> Optional[float]:
        """Measure micro-RTT in milliseconds via high-resolution TCP socket probe."""
        ip = target_ip or self.gateway
        if not ip:
            return None

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.probe_timeout)
        t_start = time.perf_counter()
        try:
            sock.connect((ip, self.probe_port))
            t_end = time.perf_counter()
            return (t_end - t_start) * 1000.0
        except ConnectionRefusedError:
            # Gateway TCP RST arrived — valid round-trip time confirmation!
            t_end = time.perf_counter()
            return (t_end - t_start) * 1000.0
        except (socket.timeout, TimeoutError):
            return None
        except OSError:
            return None
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def collect(self) -> RFMetric:
        """Perform a single synchronous sensing probe."""
        now = time.time()
        rssi = self.read_rssi()
        rtt_ms = self.measure_rtt()
        return RFMetric(
            timestamp=now,
            rssi=rssi,
            rtt_ms=rtt_ms,
            gateway=self.gateway,
            interface=sys.platform,
        )
