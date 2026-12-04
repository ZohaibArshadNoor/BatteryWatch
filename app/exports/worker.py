"""Worker thread for running Excel and CSV exports without blocking the GUI."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PySide6 import QtCore

from app.exports.csv_export import export_csv_bundle
from app.exports.excel_export import export_excel_workbook


class ExportWorker(QtCore.QThread):
    """Runs Excel and/or CSV exports in a background Qt thread with progress signals."""

    progress = QtCore.Signal(int, str)
    finished_ok = QtCore.Signal(list)
    failed = QtCore.Signal(str)

    def __init__(
        self,
        db_path: Path,
        output_dir: Path,
        export_excel: bool = True,
        export_csv: bool = True,
        start_utc: str | None = None,
        end_utc: str | None = None,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._db_path = Path(db_path)
        self._output_dir = Path(output_dir)
        self._export_excel = export_excel
        self._export_csv = export_csv
        self._start_utc = start_utc
        self._end_utc = end_utc

    def run(self) -> None:
        try:
            outputs: list[str] = []
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            self._output_dir.mkdir(parents=True, exist_ok=True)

            if self._export_excel:
                xlsx_path = self._output_dir / f"BatteryWatch_{stamp}.xlsx"
                export_excel_workbook(
                    db_path=self._db_path,
                    output_path=xlsx_path,
                    start_utc=self._start_utc,
                    end_utc=self._end_utc,
                    on_progress=lambda pct, msg: self.progress.emit(
                        pct // 2 if self._export_csv else pct,
                        msg,
                    ),
                )
                outputs.append(str(xlsx_path))

            if self._export_csv:
                csv_dir = self._output_dir / f"BatteryWatch_CSV_{stamp}"
                base = 50 if self._export_excel else 0
                span = 50 if self._export_excel else 100
                files = export_csv_bundle(
                    db_path=self._db_path,
                    output_dir=csv_dir,
                    start_utc=self._start_utc,
                    end_utc=self._end_utc,
                    on_progress=lambda pct, msg: self.progress.emit(
                        base + int(pct * span / 100),
                        msg,
                    ),
                )
                outputs.extend(str(p) for p in files.values())

            self.progress.emit(100, "Export complete")
            self.finished_ok.emit(outputs)
        except Exception as exc:
            self.failed.emit(str(exc))
