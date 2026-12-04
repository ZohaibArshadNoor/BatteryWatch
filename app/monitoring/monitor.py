"""1-second monotonic battery polling loop with gap, startup retry, and sleep/resume handling."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import threading
import time
from typing import Any, Callable

from app.battery.interface import BatteryReader
from app.core.enums import EventType, GapCause, MonitoringState
from app.core.models import (
    BatteryReading,
    MonitoringGap,
    format_utc_iso,
    utc_now_iso,
)


def _parse_iso_utc(ts_utc: str) -> datetime:
    if ts_utc.endswith("Z"):
        ts_utc = ts_utc[:-1] + "+00:00"
    return datetime.fromisoformat(ts_utc)


class BatteryMonitor:
    """Polls a BatteryReader on a 1-second monotonic schedule in a worker thread."""

    def __init__(
        self,
        reader: BatteryReader,
        poll_interval_s: float = 1.0,
        gap_threshold_s: float = 3.0,
        startup_retry_max_attempts: int = 5,
        startup_retry_base_delay_s: float = 0.5,
        on_sample: Callable[[BatteryReading, bool, MonitoringGap | None], None] | None = None,
        on_gap: Callable[[MonitoringGap], None] | None = None,
        on_power_event: Callable[[str, str, int, dict[str, Any]], None] | None = None,
        on_state_change: Callable[[MonitoringState], None] | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
        clock_fn: Callable[[], float] = time.monotonic,
        wall_clock_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._reader = reader
        self._poll_interval_s = max(0.1, float(poll_interval_s))
        self._gap_threshold_s = max(1.0, float(gap_threshold_s))
        self._startup_retry_max_attempts = max(1, int(startup_retry_max_attempts))
        self._startup_retry_base_delay_s = max(0.0, float(startup_retry_base_delay_s))

        self._on_sample = on_sample
        self._on_gap = on_gap
        self._on_power_event = on_power_event
        self._on_state_change = on_state_change
        self._on_log = on_log

        self._clock_fn = clock_fn
        self._wall_clock_fn = wall_clock_fn
        self._sleep_fn = sleep_fn

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._paused = False
        self._thread: threading.Thread | None = None
        self._state = MonitoringState.STOPPED

        self._last_mono_ms: int | None = None
        self._last_ts_utc: str | None = None
        self._last_sample_failed = False
        self._has_valid_reading = False
        self._startup_failures = 0
        self._suspended_at_utc: str | None = None
        self._suspended_mono_ms: int | None = None
        self._pending_after_gap = False

    @property
    def state(self) -> MonitoringState:
        return self._state

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_paused(self) -> bool:
        return self._paused

    def _set_state(self, new_state: MonitoringState) -> None:
        if self._state != new_state:
            self._state = new_state
            if self._on_state_change is not None:
                self._on_state_change(new_state)

    def _log(self, level: str, message: str) -> None:
        if self._on_log is not None:
            self._on_log(level, "monitoring", message)

    def notify_suspend(self, ts_utc: str | None = None, mono_ms: int | None = None) -> None:
        """Record an OS suspend transition from WM_POWERBROADCAST."""
        now_utc, tz_offset = (ts_utc, 0) if ts_utc else utc_now_iso()
        if ts_utc is not None:
            tz_offset = int(datetime.now().astimezone().utcoffset().total_seconds() // 60)
        now_mono = mono_ms if mono_ms is not None else int(self._clock_fn() * 1000)

        with self._lock:
            self._suspended_at_utc = now_utc
            self._suspended_mono_ms = now_mono
            self._pending_after_gap = True
        self._log("INFO", f"System suspend broadcast received at {now_utc}")
        if self._on_power_event is not None:
            self._on_power_event(
                EventType.SLEEP.value,
                now_utc,
                tz_offset,
                {"mono_ms": now_mono, "source": "WM_POWERBROADCAST"},
            )

    def notify_resume(self, ts_utc: str | None = None, mono_ms: int | None = None) -> None:
        """Record an OS resume transition from WM_POWERBROADCAST."""
        now_utc, tz_offset = (ts_utc, 0) if ts_utc else utc_now_iso()
        if ts_utc is not None:
            tz_offset = int(datetime.now().astimezone().utcoffset().total_seconds() // 60)
        now_mono = mono_ms if mono_ms is not None else int(self._clock_fn() * 1000)

        with self._lock:
            suspend_ts = self._suspended_at_utc
            self._pending_after_gap = True
        self._log("INFO", f"System resume broadcast received at {now_utc}")
        if self._on_power_event is not None:
            self._on_power_event(
                EventType.RESUME.value,
                now_utc,
                tz_offset,
                {
                    "mono_ms": now_mono,
                    "suspended_at_utc": suspend_ts,
                    "source": "WM_POWERBROADCAST",
                },
            )

    def _safe_read(self, now_mono_ms: int) -> BatteryReading:
        t0 = self._clock_fn()
        try:
            reading = self._reader.read()
            if reading.mono_ms <= 0:
                reading.mono_ms = now_mono_ms
            return reading
        except Exception as exc:
            ts_utc, tz_offset = utc_now_iso()
            latency_ms = int(round((self._clock_fn() - t0) * 1000.0))
            self._log("ERROR", f"Battery read raised exception: {exc}")
            return BatteryReading(
                ts_utc=ts_utc,
                tz_offset_min=tz_offset,
                mono_ms=now_mono_ms,
                read_latency_ms=latency_ms,
                read_error=str(exc),
                raw_json=json.dumps({"exception": str(exc)}),
            )

    def poll_once(self) -> BatteryReading | None:
        """Execute a single polling cycle synchronously. Returns None if paused."""
        if self._paused:
            return None

        now_mono_ms = int(self._clock_fn() * 1000)
        reading = self._safe_read(now_mono_ms)

        # Early startup retry with backoff when WMI/driver is not yet ready at login.
        if not self._has_valid_reading and reading.read_error and not reading.is_valid_percent:
            for attempt in range(1, self._startup_retry_max_attempts):
                if self._stop_event.is_set():
                    break
                self._startup_failures += 1
                delay = self._startup_retry_base_delay_s * (2 ** (attempt - 1))
                self._log(
                    "WARNING",
                    f"Early startup read failed (attempt {attempt}): {reading.read_error}; retrying in {delay:.2f}s",
                )
                if delay > 0:
                    if self._sleep_fn is not None:
                        self._sleep_fn(delay)
                    else:
                        self._stop_event.wait(delay)
                now_mono_ms = int(self._clock_fn() * 1000)
                reading = self._safe_read(now_mono_ms)
                if reading.is_valid_percent or not reading.read_error:
                    break

        gap: MonitoringGap | None = None
        after_gap = False

        with self._lock:
            if self._last_mono_ms is not None and self._last_ts_utc is not None:
                mono_elapsed_s = max(0.0, (reading.mono_ms - self._last_mono_ms) / 1000.0)
                try:
                    wall_elapsed_s = max(
                        0.0,
                        (_parse_iso_utc(reading.ts_utc) - _parse_iso_utc(self._last_ts_utc)).total_seconds(),
                    )
                except Exception:
                    wall_elapsed_s = mono_elapsed_s

                effective_elapsed_s = max(mono_elapsed_s, wall_elapsed_s)
                if effective_elapsed_s > self._gap_threshold_s or self._suspended_at_utc is not None:
                    if self._suspended_at_utc is not None:
                        cause = GapCause.SLEEP.value
                        gap_start = self._suspended_at_utc
                    elif self._last_sample_failed:
                        cause = GapCause.READ_FAILURE.value
                        gap_start = self._last_ts_utc
                    else:
                        cause = GapCause.UNKNOWN.value
                        gap_start = self._last_ts_utc

                    gap = MonitoringGap(
                        gap_start_utc=gap_start,
                        gap_end_utc=reading.ts_utc,
                        duration_s=round(effective_elapsed_s, 3),
                        cause=cause,
                    )
                    after_gap = True
                    self._suspended_at_utc = None
                    self._suspended_mono_ms = None
            if self._pending_after_gap:
                after_gap = True
                self._pending_after_gap = False

            self._last_mono_ms = reading.mono_ms
            self._last_ts_utc = reading.ts_utc
            self._last_sample_failed = bool(reading.read_error and not reading.is_valid_percent)
            if reading.is_valid_percent:
                self._has_valid_reading = True

        if reading.read_error and not reading.is_valid_percent:
            self._set_state(MonitoringState.ERROR)
        elif not self._paused:
            self._set_state(MonitoringState.RUNNING)

        if gap is not None:
            self._log(
                "WARNING",
                f"Monitoring gap detected ({gap.cause}): {gap.duration_s:.2f}s ({gap.gap_start_utc} -> {gap.gap_end_utc})",
            )
            if self._on_gap is not None:
                self._on_gap(gap)

        if self._on_sample is not None:
            self._on_sample(reading, after_gap, gap)

        return reading

    def start(self) -> None:
        """Start the background 1-second monotonic polling thread."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._paused = False
        self._set_state(MonitoringState.STARTING)
        self._thread = threading.Thread(
            target=self._run_loop,
            name="BatteryMonitorThread",
            daemon=True,
        )
        self._thread.start()

    def pause(self) -> None:
        """Pause polling (maintains thread, stops sampling until resumed)."""
        self._paused = True
        self._set_state(MonitoringState.PAUSED)
        self._log("INFO", "Monitoring paused by user")

    def resume(self) -> None:
        """Resume polling after a user pause, marking next reading as after_gap if needed."""
        with self._lock:
            self._pending_after_gap = True
        self._paused = False
        self._set_state(MonitoringState.RUNNING)
        self._log("INFO", "Monitoring resumed by user")

    def stop(self, timeout_s: float = 5.0) -> None:
        """Stop the polling thread cleanly and close the reader."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout_s)
        self._thread = None
        try:
            self._reader.close()
        except Exception:
            pass
        self._set_state(MonitoringState.STOPPED)

    def _run_loop(self) -> None:
        next_tick = self._clock_fn()
        while not self._stop_event.is_set():
            if not self._paused:
                self.poll_once()
            next_tick += self._poll_interval_s
            now = self._clock_fn()
            if next_tick < now - self._poll_interval_s:
                # Re-align schedule after sleep/pause so we don't burst catch-up ticks.
                next_tick = now + self._poll_interval_s
            wait_s = max(0.0, next_tick - now)
            if wait_s > 0:
                if self._sleep_fn is not None:
                    self._sleep_fn(wait_s)
                else:
                    self._stop_event.wait(wait_s)
