"""Abstract battery reader interface."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.core.models import BatteryReading, BatteryStaticInfo


class BatteryReader(ABC):
    """Hardware-independent battery telemetry reader contract."""

    @abstractmethod
    def read(self) -> BatteryReading:
        """Read a single current battery telemetry sample.

        Implementations must capture partial/total read failures in
        ``BatteryReading.read_error`` or raise an exception that the monitoring
        loop handles cleanly without crashing.
        """

    def read_static_info(self) -> BatteryStaticInfo | None:
        """Return static battery metadata if supported by the reader."""
        return None

    def close(self) -> None:
        """Release any open OS handles or COM resources."""
        return None
