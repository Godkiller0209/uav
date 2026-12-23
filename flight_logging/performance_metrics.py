"""Incremental metrics for the samples of one selected flight."""

import math


class PerformanceAccumulator:
    """Calculate cross-track, progress, duration, transition, and tolerance stats."""

    def __init__(self, tolerance_m=1.5):
        self.tolerance_m = float(tolerance_m)
        self.reset()

    def reset(self):
        self.sample_count = 0
        self.error_count = 0
        self.error_square_sum = 0.0
        self.absolute_error_sum = 0.0
        self.maximum_absolute_error_m = None
        self.duration_s = 0.0
        self.completion_percent = None
        self.segment_transitions = 0
        self.time_observed_s = 0.0
        self.time_within_tolerance_s = 0.0
        self._last_elapsed_s = None
        self._last_error_m = None
        self._last_segment_index = None

    def add_samples(self, samples):
        for sample in samples:
            elapsed = _finite(sample.get("elapsed_time_s"))
            error = _finite(sample.get("cross_track_error_m"))
            segment = sample.get("segment_index")
            if isinstance(segment, bool) or not isinstance(segment, int):
                segment = None

            if (elapsed is not None and self._last_elapsed_s is not None
                    and self._last_error_m is not None):
                delta_s = max(0.0, elapsed - self._last_elapsed_s)
                self.time_observed_s += delta_s
                if abs(self._last_error_m) <= self.tolerance_m:
                    self.time_within_tolerance_s += delta_s

            if (segment is not None and self._last_segment_index is not None
                    and segment != self._last_segment_index):
                self.segment_transitions += 1
            if segment is not None:
                self._last_segment_index = segment

            if error is not None:
                absolute = abs(error)
                self.error_count += 1
                self.error_square_sum += error * error
                self.absolute_error_sum += absolute
                if self.maximum_absolute_error_m is None:
                    self.maximum_absolute_error_m = absolute
                else:
                    self.maximum_absolute_error_m = max(
                        self.maximum_absolute_error_m, absolute
                    )
            if elapsed is not None:
                self.duration_s = max(self.duration_s, elapsed)
                self._last_elapsed_s = elapsed
            self._last_error_m = error

            progress = _finite(sample.get("trajectory_progress"))
            if progress is not None:
                progress_percent = max(0.0, min(100.0, progress * 100.0))
                self.completion_percent = max(
                    self.completion_percent or 0.0, progress_percent
                )
            self.sample_count += 1

    @property
    def rms_cross_track_error_m(self):
        if not self.error_count:
            return None
        return math.sqrt(self.error_square_sum / self.error_count)

    @property
    def mean_absolute_cross_track_error_m(self):
        if not self.error_count:
            return None
        return self.absolute_error_sum / self.error_count

    @property
    def time_within_tolerance_percent(self):
        if self.time_observed_s <= 0.0:
            return None
        return 100.0 * self.time_within_tolerance_s / self.time_observed_s


def _finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None
