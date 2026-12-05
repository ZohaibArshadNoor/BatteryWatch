"""Core enumerations and constants for BatteryWatch."""

from __future__ import annotations

from enum import Enum


class MetricKind(str, Enum):
    """Classification of every metric per Section 3 data honesty rules."""

    REPORTED = "reported"
    DERIVED = "derived"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"


class EventType(str, Enum):
    """Supported event types stored in battery_events."""

    NORMAL_DECREASE = "normal_decrease"
    ABNORMAL_DECREASE = "abnormal_decrease"
    INCREASE = "increase"
    ABNORMAL_INCREASE = "abnormal_increase"
    CHARGING_CHANGE = "charging_change"
    AC_CHANGE = "ac_change"
    CAPACITY_CHANGE = "capacity_change"
    INTERRUPTION = "interruption"
    SLEEP = "sleep"
    RESUME = "resume"


class GapCause(str, Enum):
    """Best-known cause for a monitoring gap."""

    SLEEP = "sleep"
    HIBERNATE = "hibernate"
    SHUTDOWN = "shutdown"
    CRASH = "crash"
    READ_FAILURE = "read_failure"
    UNKNOWN = "unknown"


class SessionEndReason(str, Enum):
    """Reason a monitoring session ended."""

    CLEAN_EXIT = "clean_exit"
    CRASH_DETECTED = "crash_detected"
    SHUTDOWN = "shutdown"
    UNKNOWN = "unknown"


class CapacityEvidence(str, Enum):
    """Neutral descriptive label comparing derived capacity change with percentage drop."""

    MOVED_WITH_PERCENT = "capacity_moved_with_percent"
    DID_NOT_MOVE = "capacity_did_not_move"
    UNAVAILABLE = "capacity_unavailable"


class MonitoringState(str, Enum):
    """Live state of the monitoring engine."""

    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    ERROR = "error"
    STOPPED = "stopped"


APP_NAME = "BatteryWatch"
APP_VERSION = "0.1.0"
NOT_AVAILABLE_TEXT = "Not available"
