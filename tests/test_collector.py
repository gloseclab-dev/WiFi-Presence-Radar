"""Unit tests for RFCollector cross-platform telemetry parsing."""

import socket
import unittest
from unittest.mock import MagicMock, mock_open, patch

from rfsentinel.collector import RFCollector, RFMetric


class TestRFCollector(unittest.TestCase):
    """Test suite for Wi-Fi RSSI parsing and micro-RTT probe."""

    def setUp(self):
        self.collector = RFCollector(gateway="192.168.1.1", probe_timeout=0.1)

    def test_parse_windows_netsh_percentages(self):
        """Test Windows netsh parser with various language formatting."""
        # Standard English
        out_en = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 6 AX201 160MHz
    State                  : connected
    SSID                   : Office_5G
    Radio type             : 802.11ax
    Authentication         : WPA2-Personal
    Cipher                 : CCMP
    Connection mode        : Auto Connect
    Channel                : 36
    Receive rate (Mbps)    : 866
    Transmit rate (Mbps)   : 866
    Signal                 : 86%
    Profile                : Office_5G
"""
        rssi = RFCollector.parse_windows_netsh(out_en)
        self.assertIsNotNone(rssi)
        # 86% -> (86 / 2) - 100 = -57.0 dBm
        self.assertAlmostEqual(rssi, -57.0, places=1)

        # 100% Signal
        out_100 = "Signal : 100%"
        self.assertAlmostEqual(RFCollector.parse_windows_netsh(out_100), -50.0, places=1)

        # 0% Signal
        out_0 = "Signal : 0%"
        self.assertAlmostEqual(RFCollector.parse_windows_netsh(out_0), -100.0, places=1)

        # Localized German / spaces: "Signal   : 90 %"
        out_de = "Empfang : 90 %"
        self.assertAlmostEqual(RFCollector.parse_windows_netsh(out_de), -55.0, places=1)

        # Disconnected / empty
        self.assertIsNone(RFCollector.parse_windows_netsh("The Wireless AutoConfig Service is not running."))
        self.assertIsNone(RFCollector.parse_windows_netsh(""))

    def test_parse_linux_proc_wireless(self):
        """Test Linux /proc/net/wireless parsing with dBm values."""
        proc_data = """Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
  wlan0: 0000   65.  -52.  -256        0      0      0      0      0        0
"""
        with patch("os.path.exists", return_value=True):
            with patch("builtins.open", mock_open(read_data=proc_data)):
                rssi = self.collector.read_rssi_linux("/proc/net/wireless")
                self.assertIsNotNone(rssi)
                self.assertAlmostEqual(rssi, -52.0, places=1)

    def test_parse_linux_proc_wireless_quality_scale(self):
        """Test Linux /proc/net/wireless when level is positive quality percentage."""
        proc_data = """Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
  wlan0: 0000   70.   70.  -256        0      0      0      0      0        0
"""
        with patch("os.path.exists", return_value=True):
            with patch("builtins.open", mock_open(read_data=proc_data)):
                rssi = self.collector.read_rssi_linux("/proc/net/wireless")
                self.assertIsNotNone(rssi)
                # 70 -> (70 / 2) - 100 = -65.0 dBm
                self.assertAlmostEqual(rssi, -65.0, places=1)

    def test_detect_gateway_linux_proc_route(self):
        """Test Linux /proc/net/route default gateway detection."""
        route_data = """Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT
eth0\t00000000\t0101A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0
"""
        with patch("sys.platform", "linux"):
            with patch("os.path.exists", return_value=True):
                with patch("builtins.open", mock_open(read_data=route_data)):
                    gw = RFCollector.detect_gateway()
                    self.assertEqual(gw, "192.168.1.1")

    def test_detect_gateway_windows_route_print(self):
        """Test Windows route print 0.0.0.0 regex extraction."""
        route_print_output = """
===========================================================================
Interface List
===========================================================================
IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0          0.0.0.0    192.168.1.254     192.168.1.55     25
===========================================================================
"""
        mock_proc = MagicMock()
        mock_proc.stdout = route_print_output
        with patch("sys.platform", "win32"):
            with patch("subprocess.run", return_value=mock_proc):
                gw = RFCollector.detect_gateway()
                self.assertEqual(gw, "192.168.1.254")

    @patch("socket.socket")
    def test_measure_rtt_success(self, mock_socket_cls):
        """Test TCP micro-RTT measurement on successful connect."""
        mock_sock = MagicMock()
        mock_socket_cls.return_value = mock_sock
        mock_sock.connect.return_value = None

        rtt = self.collector.measure_rtt("192.168.1.1")
        self.assertIsNotNone(rtt)
        self.assertGreaterEqual(rtt, 0.0)

    @patch("socket.socket")
    def test_measure_rtt_connection_refused(self, mock_socket_cls):
        """Test TCP micro-RTT when gateway returns TCP RST (ConnectionRefusedError)."""
        mock_sock = MagicMock()
        mock_socket_cls.return_value = mock_sock
        mock_sock.connect.side_effect = ConnectionRefusedError()

        # Should still measure valid micro-RTT because RST confirms network roundtrip
        rtt = self.collector.measure_rtt("192.168.1.1")
        self.assertIsNotNone(rtt)
        self.assertGreaterEqual(rtt, 0.0)

    @patch("socket.socket")
    def test_measure_rtt_timeout(self, mock_socket_cls):
        """Test TCP micro-RTT returns None on timeout."""
        mock_sock = MagicMock()
        mock_socket_cls.return_value = mock_sock
        mock_sock.connect.side_effect = socket.timeout()

        rtt = self.collector.measure_rtt("192.168.1.1")
        self.assertIsNone(rtt)

    def test_collect_returns_rfmetric(self):
        """Test collect() returns a properly populated RFMetric instance."""
        with patch.object(self.collector, "read_rssi", return_value=-58.0):
            with patch.object(self.collector, "measure_rtt", return_value=1.85):
                metric = self.collector.collect()
                self.assertIsInstance(metric, RFMetric)
                self.assertEqual(metric.rssi, -58.0)
                self.assertEqual(metric.rtt_ms, 1.85)
                self.assertEqual(metric.gateway, "192.168.1.1")


if __name__ == "__main__":
    unittest.main()
