"""Windows power broadcast constants and message classifier."""

from __future__ import annotations

from typing import Callable


WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_POWERBROADCAST = 0x0218

PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMPOWERSTATUSCHANGE = 0x000A
PBT_APMRESUMEAUTOMATIC = 0x0012
PBT_POWERSETTINGCHANGE = 0x8013


def classify_win32_message(
    msg_id: int,
    wparam: int,
) -> str | None:
    """Classify relevant Win32 power/session messages into logical names."""
    if msg_id == WM_POWERBROADCAST:
        wp = int(wparam) & 0xFFFF
        if wp == PBT_APMSUSPEND:
            return "suspend"
        if wp in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
            return "resume"
        if wp == PBT_APMPOWERSTATUSCHANGE:
            return "power_status_change"
    elif msg_id == WM_QUERYENDSESSION:
        return "query_end_session"
    elif msg_id == WM_ENDSESSION:
        return "end_session" if wparam else "end_session_cancelled"
    return None


class Win32PowerEventDispatcher:
    """Routes Win32 WM_POWERBROADCAST / WM_ENDSESSION events to registered handlers."""

    def __init__(
        self,
        on_suspend: Callable[[], None] | None = None,
        on_resume: Callable[[], None] | None = None,
        on_end_session: Callable[[], None] | None = None,
    ) -> None:
        self._on_suspend = on_suspend
        self._on_resume = on_resume
        self._on_end_session = on_end_session

    def handle_message(self, msg_id: int, wparam: int, lparam: int = 0) -> bool:
        """Handle a Win32 message; return True if handled for monitoring lifecycle."""
        kind = classify_win32_message(msg_id, wparam)
        if kind == "suspend" and self._on_suspend is not None:
            self._on_suspend()
            return False
        if kind == "resume" and self._on_resume is not None:
            self._on_resume()
            return False
        if kind == "end_session" and self._on_end_session is not None:
            self._on_end_session()
            return False
        return False
