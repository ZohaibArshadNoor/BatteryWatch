"""Date-range export dialog running Excel and CSV exports on a background worker thread."""

from __future__ import annotations

from datetime import datetime, time, timezone
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from app.exports.csv_export import export_csv_bundle
from app.exports.excel_export import export_excel_workbook


class _ExportWorker(QtCore.QThread):
    progress = QtCore.Signal(int, str)
    finished_ok = QtCore.Signal(str)
    failed = QtCore.Signal(str)

    def __init__(
        self,
        db_path: Path,
        exports_dir: Path,
        mode: str,
        start_utc: str | None,
        end_utc: str | None,
    ) -> None:
        super().__init__()
        self._db_path = db_path
        self._exports_dir = exports_dir
        self._mode = mode
        self._start_utc = start_utc
        self._end_utc = end_utc

    def run(self) -> None:
        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            outputs: list[str] = []
            if self._mode in ("excel", "both"):
                xlsx_path = self._exports_dir / f"BatteryWatch_Report_{stamp}.xlsx"
                export_excel_workbook(
                    self._db_path,
                    xlsx_path,
                    start_utc=self._start_utc,
                    end_utc=self._end_utc,
                    on_progress=self.progress.emit,
                )
                outputs.append(str(xlsx_path))
            if self._mode in ("csv", "both"):
                csv_dir = self._exports_dir / f"BatteryWatch_CSV_{stamp}"
                export_csv_bundle(
                    self._db_path,
                    csv_dir,
                    start_utc=self._start_utc,
                    end_utc=self._end_utc,
                    on_progress=self.progress.emit,
                )
                outputs.append(str(csv_dir))
            self.finished_ok.emit("\n".join(outputs))
        except Exception as exc:
            self.failed.emit(str(exc))


class ExportDialog(QtWidgets.QDialog):
    """Modal dialog to choose date range and export format (Excel / CSV) without blocking UI."""

    def __init__(
        self,
        db_path: Path,
        exports_dir: Path,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db_path = db_path
        self._exports_dir = exports_dir
        self._worker: _ExportWorker | None = None

        self.setWindowTitle("Export BatteryWatch Data")
        self.resize(460, 260)

        layout = QtWidgets.QVBoxLayout(self)

        self.all_dates_cb = QtWidgets.QCheckBox("Export all recorded dates")
        self.all_dates_cb.setChecked(True)
        self.all_dates_cb.toggled.connect(self._toggle_dates)
        layout.addWidget(self.all_dates_cb)

        form = QtWidgets.QFormLayout()
        today = QtCore.QDate.currentDate()
        self.start_date = QtWidgets.QDateEdit(today.addDays(-7))
        self.start_date.setCalendarPopup(True)
        self.end_date = QtWidgets.QDateEdit(today)
        self.end_date.setCalendarPopup(True)
        self.format_combo = QtWidgets.QComboBox()
        self.format_combo.addItem("Excel (.xlsx)", "excel")
        self.format_combo.addItem("CSV Bundle (.csv)", "csv")
        self.format_combo.addItem("Both Excel + CSV", "both")

        form.addRow("Start date (local):", self.start_date)
        form.addRow("End date (local):", self.end_date)
        form.addRow("Format:", self.format_combo)
        layout.addLayout(form)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.status_label = QtWidgets.QLabel("Ready")
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        self.export_btn = QtWidgets.QPushButton("Start Export")
        self.export_btn.clicked.connect(self._start_export)
        self.close_btn = QtWidgets.QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        btns.addWidget(self.export_btn)
        btns.addWidget(self.close_btn)
        layout.addLayout(btns)

        self._toggle_dates(True)

    def _toggle_dates(self, all_dates: bool) -> None:
        self.start_date.setEnabled(not all_dates)
        self.end_date.setEnabled(not all_dates)

    def _start_export(self) -> None:
        start_utc: str | None = None
        end_utc: str | None = None
        if not self.all_dates_cb.isChecked():
            local_tz = datetime.now().astimezone().tzinfo
            sd = self.start_date.date().toPython()
            ed = self.end_date.date().toPython()
            start_dt = datetime.combine(sd, time.min, tzinfo=local_tz).astimezone(timezone.utc)
            end_dt = datetime.combine(ed, time.max, tzinfo=local_tz).astimezone(timezone.utc)
            start_utc = start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            end_utc = end_dt.strftime("%Y-%m-%dT%H:%M:%S.999Z")

        self.export_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        self._worker = _ExportWorker(
            self._db_path,
            self._exports_dir,
            str(self.format_combo.currentData()),
            start_utc,
            end_utc,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_done)
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress_bar.setValue(pct)
        self.status_label.setText(msg)

    def _on_done(self, paths_text: str) -> None:
        self.export_btn.setEnabled(True)
        self.progress_bar.setValue(100)
        self.status_label.setText("Export completed.")
        QtWidgets.QMessageBox.information(self, "Export Complete", f"Saved to:\n{paths_text}")

    def _on_error(self, err: str) -> None:
        self.export_btn.setEnabled(True)
        self.status_label.setText(f"Export failed: {err}")
        QtWidgets.QMessageBox.critical(self, "Export Failed", err)
