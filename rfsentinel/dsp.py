"""Digital Signal Processing (DSP) and RF multipath sensor fusion engine.

Provides baseline calibration, sliding-window standard deviation tracking,
fused multipath motion scoring (65% RSSI variance + 35% RTT jitter),
Exponential Moving Average (EMA) smoothing, and discrete state classification.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Deque, List, Optional


class RFState(str, Enum):
    """Discrete RF environment states."""
    CALIBRATING = "CALIBRATING"
    STILL = "STILL"
    SUBTLE = "SUBTLE"
    MOTION = "MOTION"


@dataclass(frozen=True)
class DSPResult:
    """State classification and analytical telemetry from DSP cycle."""
    state: str
    score: float             # 0.0 - 100.0
    raw_score: float         # Pre-EMA raw fused score
    rssi: Optional[float]    # Current RSSI in dBm
    rtt_ms: Optional[float]  # Current RTT in ms
    rssi_std: float          # Instantaneous sliding-window RSSI std dev
    rtt_std: float           # Instantaneous sliding-window RTT std dev
    base_rssi_std: float     # Calibrated baseline RSSI std dev
    base_rtt_std: float      # Calibrated baseline RTT std dev
    timestamp: float


def calculate_std(values: List[float]) -> float:
    """Calculate sample standard deviation using Python standard library."""
    n = len(values)
    if n < 2:
        return 0.0
    mean = sum(values) / n
    variance = sum((x - mean) ** 2 for x in values) / (n - 1)
    return math.sqrt(max(0.0, variance))


class DSPProcessor:
    """Real-time RF multipath sensor fusion and state classifier."""

    def __init__(
        self,
        window_size: int = 16,
        calibrate_samples: int = 32,
        motion_threshold: float = 45.0,
        subtle_threshold: float = 18.0,
        ema_alpha: float = 0.35,
        min_std_floor: float = 0.05,
    ) -> None:
        self.window_size = window_size
        self.calibrate_samples = calibrate_samples
        self.motion_threshold = motion_threshold
        self.subtle_threshold = subtle_threshold
        self.ema_alpha = ema_alpha
        self.min_std_floor = min_std_floor

        # Calibration buffers
        self._cal_rssi: List[float] = []
        self._cal_rtt: List[float] = []
        self._is_calibrated: bool = False

        # Calibrated baselines
        self._base_rssi_std: float = min_std_floor
        self._base_rtt_std: float = min_std_floor

        # Sliding analysis windows
        self._rssi_window: Deque[float] = deque(maxlen=window_size)
        self._rtt_window: Deque[float] = deque(maxlen=window_size)

        # Filters and state
        self._ema_score: float = 0.0
        self._last_state: RFState = RFState.CALIBRATING
        self._last_rssi: Optional[float] = None
        self._last_rtt: Optional[float] = None

    @property
    def is_calibrated(self) -> bool:
        return self._is_calibrated

    @property
    def base_rssi_std(self) -> float:
        return self._base_rssi_std

    @property
    def base_rtt_std(self) -> float:
        return self._base_rtt_std

    def reset_calibration(self) -> None:
        """Reset calibration state and re-enter CALIBRATING phase."""
        self._cal_rssi.clear()
        self._cal_rtt.clear()
        self._is_calibrated = False
        self._base_rssi_std = self.min_std_floor
        self._base_rtt_std = self.min_std_floor
        self._ema_score = 0.0
        self._last_state = RFState.CALIBRATING

    def update(
        self,
        rssi: Optional[float],
        rtt_ms: Optional[float],
        timestamp: float,
    ) -> DSPResult:
        """Ingest new sensor metric, evaluate sliding windows, and classify state."""
        # Update last known values for fallback if intermittent drops occur
        if rssi is not None:
            self._last_rssi = rssi
            self._rssi_window.append(rssi)
        elif self._last_rssi is not None:
            self._rssi_window.append(self._last_rssi)

        if rtt_ms is not None:
            self._last_rtt = rtt_ms
            self._rtt_window.append(rtt_ms)
        elif self._last_rtt is not None:
            self._rtt_window.append(self._last_rtt)

        # Phase 1: Baseline Calibration
        if not self._is_calibrated:
            if rssi is not None:
                self._cal_rssi.append(rssi)
            if rtt_ms is not None:
                self._cal_rtt.append(rtt_ms)

            # Check if calibration target samples gathered
            sample_count = max(len(self._cal_rssi), len(self._cal_rtt))
            if sample_count >= self.calibrate_samples:
                calc_rssi_std = calculate_std(self._cal_rssi) if len(self._cal_rssi) >= 2 else self.min_std_floor
                calc_rtt_std = calculate_std(self._cal_rtt) if len(self._cal_rtt) >= 2 else self.min_std_floor

                self._base_rssi_std = max(calc_rssi_std, self.min_std_floor)
                self._base_rtt_std = max(calc_rtt_std, self.min_std_floor)
                self._is_calibrated = True
                self._last_state = RFState.STILL

            return DSPResult(
                state=self._last_state.value,
                score=0.0,
                raw_score=0.0,
                rssi=rssi,
                rtt_ms=rtt_ms,
                rssi_std=0.0,
                rtt_std=0.0,
                base_rssi_std=self._base_rssi_std,
                base_rtt_std=self._base_rtt_std,
                timestamp=timestamp,
            )

        # Phase 2: Instantaneous Window Variance
        curr_rssi_std = calculate_std(list(self._rssi_window)) if len(self._rssi_window) >= 2 else 0.0
        curr_rtt_std = calculate_std(list(self._rtt_window)) if len(self._rtt_window) >= 2 else 0.0

        # Variance ratios relative to calibrated baseline
        rssi_ratio = curr_rssi_std / self._base_rssi_std
        rtt_ratio = curr_rtt_std / self._base_rtt_std

        # Excess variance above baseline (baseline stillness produces ratio ~ 1.0)
        rssi_excess = max(0.0, rssi_ratio - 1.0)
        rtt_excess = max(0.0, rtt_ratio - 1.0)

        # Sensor Fusion: 65% RSSI variance ratio + 35% RTT jitter ratio
        fused_excess = (0.65 * rssi_excess) + (0.35 * rtt_excess)

        # Map excess to 0-100 score (calibrated scale factor 40.0)
        raw_score = min(100.0, fused_excess * 40.0)

        # Exponential Moving Average (EMA) smoothing
        self._ema_score = (self.ema_alpha * raw_score) + ((1.0 - self.ema_alpha) * self._ema_score)
        smoothed_score = round(self._ema_score, 2)

        # Phase 3: State Classification
        if smoothed_score >= self.motion_threshold:
            state = RFState.MOTION
        elif smoothed_score >= self.subtle_threshold:
            state = RFState.SUBTLE
        else:
            state = RFState.STILL

        self._last_state = state

        return DSPResult(
            state=state.value,
            score=smoothed_score,
            raw_score=round(raw_score, 2),
            rssi=rssi,
            rtt_ms=rtt_ms,
            rssi_std=round(curr_rssi_std, 3),
            rtt_std=round(curr_rtt_std, 3),
            base_rssi_std=round(self._base_rssi_std, 3),
            base_rtt_std=round(self._base_rtt_std, 3),
            timestamp=timestamp,
        )
