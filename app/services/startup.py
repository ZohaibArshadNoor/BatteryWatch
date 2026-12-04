"""Windows startup registration via HKCU\\...\\Run with self-repair and StartupApproved respect."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
import winreg

DEFAULT_RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
DEFAULT_APPROVED_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
DEFAULT_VALUE_NAME = "BatteryWatch"


def build_startup_command(
    executable_path: Path | None = None,
    script_path: Path | None = None,
    packaged: bool | None = None,
) -> str:
    """Build the quoted startup command for packaged EXE or pythonw.exe dev mode."""
    is_frozen = bool(getattr(sys, "frozen", False)) if packaged is None else packaged
    if is_frozen:
        exe = executable_path or Path(sys.executable)
        return f'"{exe.resolve()}" --minimized --autostart'

    py_exe = executable_path or Path(sys.executable)
    pythonw = py_exe.with_name("pythonw.exe")
    launcher = pythonw if pythonw.exists() else py_exe
    entry = script_path or (Path(__file__).resolve().parents[1] / "main.py")
    return f'"{launcher.resolve()}" "{entry.resolve()}" --minimized --autostart'


@dataclass(slots=True)
class StartupStatus:
    """Snapshot of the Windows startup registration state."""

    registered: bool
    owner_disabled: bool
    effective_enabled: bool
    registered_command: str | None
    expected_command: str


class WindowsStartupManager:
    """Manages BatteryWatch startup registration under HKCU without admin privileges."""

    def __init__(
        self,
        value_name: str = DEFAULT_VALUE_NAME,
        run_key_path: str = DEFAULT_RUN_KEY_PATH,
        approved_key_path: str = DEFAULT_APPROVED_KEY_PATH,
        expected_command: str | None = None,
    ) -> None:
        self._value_name = value_name
        self._run_key_path = run_key_path
        self._approved_key_path = approved_key_path
        self._expected_command = expected_command or build_startup_command()

    @property
    def expected_command(self) -> str:
        return self._expected_command

    def get_registered_command(self) -> str | None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._run_key_path, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, self._value_name)
                return str(val)
        except FileNotFoundError:
            return None

    def is_owner_disabled(self) -> bool:
        """Return True if Task Manager Startup tab disabled the entry via StartupApproved."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._approved_key_path, 0, winreg.KEY_READ) as key:
                raw, _ = winreg.QueryValueEx(key, self._value_name)
                if isinstance(raw, (bytes, bytearray)) and len(raw) >= 1:
                    # Windows stores 0x02 for enabled, 0x03 (or odd status byte) for disabled.
                    return (raw[0] & 0x01) == 1 or raw[0] == 0x03
                return False
        except FileNotFoundError:
            return False

    def get_status(self) -> StartupStatus:
        reg_cmd = self.get_registered_command()
        owner_disabled = self.is_owner_disabled()
        registered = reg_cmd is not None
        return StartupStatus(
            registered=registered,
            owner_disabled=owner_disabled,
            effective_enabled=registered and not owner_disabled,
            registered_command=reg_cmd,
            expected_command=self._expected_command,
        )

    def enable(self, command: str | None = None) -> str:
        """Register or update the Run key entry."""
        cmd = command or self._expected_command
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self._run_key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, self._value_name, 0, winreg.REG_SZ, cmd)
        return cmd

    def disable(self) -> bool:
        """Remove the Run key entry if present. Returns True if an entry was removed."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._run_key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, self._value_name)
                return True
        except FileNotFoundError:
            return False

    def sync_on_launch(self, setting_enabled: bool, is_first_run: bool = False) -> tuple[StartupStatus, bool]:
        """Apply first-run registration or self-repair moved executable path.

        Respects Task Manager's StartupApproved disabled state and never
        silently re-enables a disabled entry.
        Returns (status, did_repair_or_create).
        """
        status = self.get_status()
        if status.owner_disabled:
            return status, False

        if is_first_run and setting_enabled and not status.registered:
            self.enable()
            return self.get_status(), True

        if setting_enabled:
            if not status.registered or status.registered_command != self._expected_command:
                self.enable()
                return self.get_status(), True

        return status, False
