"""Unit tests for DSP sensor fusion engine and alert dispatcher."""

import time
import unittest
from unittest.mock import MagicMock, patch

from rfsentinel.alerts import AlertDispatcher
from rfsentinel.dsp import DSPProcessor, DSPResult, RFState, calculate_std


class TestDSPProcessor(unittest.TestCase):
    """Test suite for baseline calibration, sliding window std dev, and classification."""

    def setUp(self):
        self.dsp = DSPProcessor(
            window_size=16,
            calibrate_samples=10,
            motion_threshold=45.0,
            subtle_threshold=18.0,
            ema_alpha=0.5,
        )

    def test_calculate_std(self):
        """Test basic standard deviation calculations."""
        self.assertEqual(calculate_std([]), 0.0)
        self.assertEqual(calculate_std([5.0]), 0.0)
        # Identical numbers -> variance = 0
        self.assertAlmostEqual(calculate_std([10.0, 10.0, 10.0]), 0.0, places=5)
        # Sample with known variance
        vals = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]
        # sample std of vals: mean=5.0, var = (9+1+1+1+0+0+4+16)/7 = 32/7 = 4.5714 -> sqrt ~ 2.138
        self.assertAlmostEqual(calculate_std(vals), 2.138, places=2)

    def test_calibration_phase(self):
        """Test processor stays in CALIBRATING until target samples reached."""
        t = 1000.0
        for i in range(9):
            res = self.dsp.update(rssi=-50.0, rtt_ms=1.5, timestamp=t + i)
            self.assertEqual(res.state, RFState.CALIBRATING.value)
            self.assertFalse(self.dsp.is_calibrated)

        # 10th sample completes calibration
        res = self.dsp.update(rssi=-50.0, rtt_ms=1.5, timestamp=t + 9)
        self.assertTrue(self.dsp.is_calibrated)
        self.assertEqual(res.state, RFState.STILL.value)
        # Should have respected min_std_floor
        self.assertGreaterEqual(self.dsp.base_rssi_std, 0.05)
        self.assertGreaterEqual(self.dsp.base_rtt_std, 0.05)

    def test_still_environment(self):
        """Test continuous low-variance stillness maintains STILL state."""
        # Calibrate with slight natural jitter
        base_rssi = [-50.0, -50.1, -49.9, -50.0, -50.1, -50.0, -49.9, -50.0, -50.1, -50.0]
        base_rtt = [1.5, 1.6, 1.4, 1.5, 1.5, 1.6, 1.4, 1.5, 1.5, 1.6]
        t = 1000.0
        for i in range(10):
            self.dsp.update(rssi=base_rssi[i], rtt_ms=base_rtt[i], timestamp=t + i)

        self.assertTrue(self.dsp.is_calibrated)

        # Stream 15 more samples with the same stillness
        for i in range(15):
            res = self.dsp.update(rssi=base_rssi[i % 10], rtt_ms=base_rtt[i % 10], timestamp=t + 10 + i)

        self.assertEqual(res.state, RFState.STILL.value)
        self.assertLess(res.score, 18.0)

    def test_subtle_motion_detection(self):
        """Test moderate signal perturbations trigger SUBTLE state."""
        # Fast calibrate with synthetic flat baseline
        for i in range(10):
            self.dsp.update(rssi=-50.0, rtt_ms=1.5, timestamp=1000.0 + i)

        # Introduce moderate fluctuations (e.g. human breathing or subtle limb movement)
        subtle_rssi = [-50.0, -51.2, -48.8, -50.5, -49.2, -51.0, -49.0, -50.8]
        subtle_rtt = [1.5, 2.2, 1.1, 2.0, 1.3, 2.1, 1.2, 2.3]

        final_res = None
        for i in range(len(subtle_rssi)):
            final_res = self.dsp.update(
                rssi=subtle_rssi[i],
                rtt_ms=subtle_rtt[i],
                timestamp=1010.0 + i,
            )

        self.assertIsNotNone(final_res)
        self.assertIn(final_res.state, (RFState.SUBTLE.value, RFState.MOTION.value))
        self.assertGreaterEqual(final_res.score, 18.0)

    def test_motion_detection_trigger(self):
        """Test heavy multipath disturbance triggers MOTION state."""
        for i in range(10):
            self.dsp.update(rssi=-50.0, rtt_ms=1.5, timestamp=1000.0 + i)

        # High variance multipath oscillation
        severe_rssi = [-42.0, -65.0, -40.0, -62.0, -43.0, -64.0, -39.0, -66.0]
        severe_rtt = [1.5, 25.0, 1.2, 30.0, 2.0, 28.0, 1.1, 35.0]

        final_res = None
        for i in range(len(severe_rssi)):
            final_res = self.dsp.update(
                rssi=severe_rssi[i],
                rtt_ms=severe_rtt[i],
                timestamp=1010.0 + i,
            )

        self.assertIsNotNone(final_res)
        self.assertEqual(final_res.state, RFState.MOTION.value)
        self.assertGreaterEqual(final_res.score, 45.0)

    def test_reset_calibration(self):
        """Test reset_calibration re-initializes internal buffers."""
        for i in range(10):
            self.dsp.update(rssi=-50.0, rtt_ms=1.5, timestamp=1000.0 + i)
        self.assertTrue(self.dsp.is_calibrated)

        self.dsp.reset_calibration()
        self.assertFalse(self.dsp.is_calibrated)
        res = self.dsp.update(rssi=-50.0, rtt_ms=1.5, timestamp=2000.0)
        self.assertEqual(res.state, RFState.CALIBRATING.value)


class TestAlertDispatcher(unittest.TestCase):
    """Test suite for alert delivery and cooldown management."""

    def test_alert_cooldown_and_dispatch(self):
        alerter = AlertDispatcher(
            telegram_token="test_token",
            telegram_chat_id="123456",
            webhook_url="http://localhost:9999/webhook",
            cooldown=10.0,
        )
        self.assertTrue(alerter.is_configured)

        mock_motion = DSPResult(
            state="MOTION",
            score=78.5,
            raw_score=82.0,
            rssi=-55.0,
            rtt_ms=15.2,
            rssi_std=3.45,
            rtt_std=8.12,
            base_rssi_std=0.25,
            base_rtt_std=0.35,
            timestamp=time.time(),
        )

        mock_still = DSPResult(
            state="STILL",
            score=5.0,
            raw_score=4.0,
            rssi=-55.0,
            rtt_ms=1.2,
            rssi_std=0.2,
            rtt_std=0.3,
            base_rssi_std=0.25,
            base_rtt_std=0.35,
            timestamp=time.time(),
        )

        with patch.object(alerter, "_post_json", return_value=True):
            # Still state -> no alert
            self.assertFalse(alerter.process(mock_still))
            self.assertEqual(alerter.alert_count, 0)

            # First motion -> triggered!
            self.assertTrue(alerter.process(mock_motion))
            self.assertEqual(alerter.alert_count, 1)

            # Immediate second motion within cooldown -> suppressed
            self.assertFalse(alerter.process(mock_motion))
            self.assertEqual(alerter.alert_count, 1)

            # Move last_alert_time backwards past cooldown
            alerter._last_alert_time -= 15.0
            self.assertTrue(alerter.process(mock_motion))
            self.assertEqual(alerter.alert_count, 2)


if __name__ == "__main__":
    unittest.main()
