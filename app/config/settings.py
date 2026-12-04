"""Application configuration and environment-aware paths."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import sys


def is_packaged() -> bool:
    """Return True when running from a frozen PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def default_base_dir(project_root: Path | None = None) -> Path:
    """Return %LOCALAPPDATA%\\BatteryWatch in packaged mode, or project root in dev mode."""
    if is_packaged():
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "BatteryWatch"
        return Path.home() / "AppData" / "Local" / "BatteryWatch"
    if project_root is not None:
        return project_root
    return Path(__file__).resolve().parents[2]


@dataclass(slots=True)
class AppConfig:
    """Runtime configuration for BatteryWatch."""

    data_dir: Path
    logs_dir: Path
    exports_dir: Path
    backups_dir: Path
    db_path: Path
    poll_interval_s: float = 1.0
    gap_threshold_s: float = 3.0
    sample_flush_interval_s: float = 5.0
    fcc_change_threshold_pct: float = 2.0
    remaining_change_threshold_pct: float = 3.0
    backup_interval_hours: float = 6.0
    max_backups: int = 10
    max_write_buffer_samples: int = 5000
    startup_retry_max_attempts: int = 5
    startup_retry_base_delay_s: float = 0.5
    enable_wmi_fallback: bool = True
    import_powercfg_on_start: bool = True

    @classmethod
    def from_base_dir(cls, base_dir: Path | None = None, packaged: bool | None = None) -> "AppConfig":
        """Build configuration from a base directory."""
        use_packaged = is_packaged() if packaged is None else packaged
        if base_dir is None:
            if use_packaged:
                root = default_base_dir()
                data_dir = root
            else:
                root = default_base_dir()
                data_dir = root / "data"
            logs_dir = root / "logs"
            exports_dir = root / "exports"
        else:
            root = Path(base_dir)
            data_dir = root if use_packaged else (root / "data")
            logs_dir = root / "logs"
            exports_dir = root / "exports"

        backups_dir = data_dir / "backups"
        db_path = data_dir / "batterywatch.db"
        return cls(
            data_dir=data_dir,
            logs_dir=logs_dir,
            exports_dir=exports_dir,
            backups_dir=backups_dir,
            db_path=db_path,
        )

    def ensure_directories(self) -> None:
        """Create required runtime directories if they do not exist."""
        for path in (self.data_dir, self.backups_dir, self.logs_dir, self.exports_dir):
            path.mkdir(parents=True, exist_ok=True)
