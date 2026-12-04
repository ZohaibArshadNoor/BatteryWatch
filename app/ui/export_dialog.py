"""Export dialog allowing date-range selection, format choice, and progress tracking."""

from __future__ import annotations

from datetime import datetime, time, timezone
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from app.exports.worker import ExportWorker


class ExportDialog(QtWidgets.QDialog):
    """Modal dialog for exporting BatteryWatch data to Excel and/or CSV."""

    def __init__(
        self,
        db_path: Path,
        exports_dir: Path,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db_path = Path(db_path)
        self._exports_dir = Path(exports_dir)
        self._worker: ExportWorker | None = None

        self.setWindowTitle("Export BatteryWatch Data")
        self.resize(440, 260)

        layout = QtWidgets.QVBoxLayout(self)

        self.all_range_cb = QtWidgets.QCheckBox("Export all recorded history")
        self.all_range_cb.setChecked(True)
        self.all_range_cb.toggled.connect(self._toggle_dates)
        layout.addWidget(self.all_range_cb)

        form = QtWidgets.QFormLayout()
        today = QtCore.QDate.currentDate()
        self.start_date = QtWidgets.QDateEdit(today.addDays(-7))
        self.start_date.setCalendarPopup(True)
        self.end_date = QtWidgets.QDateEdit(today)
        self.end_date.setCalendarPopup(True)
        form.addRow("From date (local):", self.start_date)
        form.addRow("To date (local):", self.end_date)
        layout.addLayout(form)
        self._toggle_dates(True)

        self.excel_cb = QtWidgets.QCheckBox("Excel Workbook (.xlsx, 6 worksheets + charts)")
        self.excel_cb.setChecked(True)
        self.csv_cb = QtWidgets.QCheckBox("CSV Bundle (UTF-8, one file per table)")
        self.csv_cb.setChecked(True)
        layout.addWidget(self.excel_cb)
        layout.addWidget(self.csv_cb)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.status_lbl = QtWidgets.QLabel(f"Destination: {self._exports_dir}")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        self.start_btn = QtWidgets.QPushButton("Start Export")
        self.start_btn.clicked.connect(self._start_export)
        self.close_btn = QtWidgets.QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        btns.addWidget(self.start_btn)
        btns.addWidget(self.close_btn)
        layout.addLayout(btns)

    def _toggle_dates(self, export_all: bool) -> None:
        self.start_date.setEnabled(not export_all)
        self.end_date.setEnabled(not export_all)

    def _selected_utc_bounds(self) -> tuple[str | None, str | None]:
        if self.all_range_cb.isChecked():
            return None, None
        local_tz = datetime.now().astimezone().tzinfo
        sd = self.start_date.date().toPython()
        ed = self.end_date.date().toPython()
        dt_start = datetime.combine(sd, time.min, tzinfo=local_tz).astimezone(timezone.utc)
        dt_end = datetime.combine(ed, time.max, tzinfo=local_tz).astimezone(timezone.utc)
        return dt_start.strftime("%Y-%m-%dT%H:%M:%S.000Z"), dt_end.strftime("%Y-%m-%dT%H:%M:%S.999Z")

    def _start_export(self) -> None:
        if not self.excel_cb.isChecked() and not self.csv_cb.isChecked():
            QtWidgets.QMessageBox.warning(self, "Export", "Select at least one export format.")
            return
        start_utc, end_utc = self._selected_utc_bounds()
        self.start_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        self.status_lbl.setText("Exporting in background...")

        self._worker = ExportWorker(
            db_path=self._db_path,
            output_dir=self._exports_dir,
            export_excel=self.excel_cb.isChecked(),
            export_csv=self.csv_cb.isChecked(),
            start_utc=start_utc,
            end_utc=end_utc,
            parent=self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress_bar.setValue(pct)
        self.status_lbl.setText(msg)

    def _on_finished(self, outputs: list[str]) -> None:
        self.start_btn.setEnabled(True)
        self.progress_bar.setValue(100)
        self.status_lbl.setText(f"Completed ({len(outputs)} file(s) saved in {self._exports_dir})")

    def _on_failed(self, err: str) -> None:
        self.start_btn.setEnabled(True)
        self.status_lbl.setText(f"Export failed: {err}")
