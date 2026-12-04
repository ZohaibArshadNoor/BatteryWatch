"""Fake battery reader for automated tests ONLY.

Never import or instantiate this reader in production monitoring paths.
"""

from __future__ import annotations

from collections import deque
from typing import Callable, Iterable

from app.battery.interface import BatteryReader
from app.core.models import BatteryReading, BatteryStaticInfo


ReadingStep = BatteryReading | Exception | Callable[[], BatteryReading]


class FakeBatteryReader(BatteryReader):
    """Deterministic sequence-driven BatteryReader for unit and integration tests."""

    def __init__(
        self,
        steps: Iterable[ReadingStep] = (),
        static_info: BatteryStaticInfo | None = None,
        repeat_last: bool = False,
    ) -> None:
        self._steps: deque[ReadingStep] = deque(steps)
        self._static_info = static_info
        self._repeat_last = repeat_last
        self._last_reading: BatteryReading | None = None
        self.read_count = 0
        self.closed = False

    def push(self, step: ReadingStep) -> None:
        """Append another reading or exception to the queue."""
        self._steps.append(step)

    def read(self) -> BatteryReading:
        self.read_count += 1
        if not self._steps:
            if self._repeat_last and self._last_reading is not None:
                return self._last_reading
            raise StopIteration("FakeBatteryReader has no remaining steps")
        step = self._steps.popleft()
        if isinstance(step, Exception):
            raise step
        reading = step() if callable(step) else step
        self._last_reading = reading
        return reading

    def read_static_info(self) -> BatteryStaticInfo | None:
        return self._static_info

    def close(self) -> None:
        self.closed = True
