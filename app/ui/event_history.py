"""Searchable, filterable, sortable Event History table widget."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from app.core.enums import CapacityEvidence, EventType, NOT_AVAILABLE_TEXT


def _format_local_date_time(ts_utc: str, tz_offset_min: int | None) -> tuple[str, str]:
    try:
        iso = ts_utc[:-1] + "+00:00" if ts_utc.endswith("Z") else ts_utc
        dt = datetime.fromisoformat(iso)
        if tz_offset_min is not None:
            dt = dt.astimezone(timezone(timedelta(minutes=int(tz_offset_min))))
        return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S.%f")[:-3]
    except Exception:
        return ts_utc[:10], ts_utc


class _NumericSortItem(QtWidgets.QTableWidgetItem):
    """QTableWidgetItem that sorts numerically using UserRole when available."""

    def __lt__(self, other: QtWidgets.QTableWidgetItem) -> bool:
        v1 = self.data(QtCore.Qt.ItemDataRole.UserRole)
        v2 = other.data(QtCore.Qt.ItemDataRole.UserRole)
        if v1 is not None and v2 is not None:
            try:
                return float(v1) < float(v2)
            except (TypeError, ValueError):
                pass
        return super().__lt__(other)


class EventHistoryWidget(QtWidgets.QWidget):
    """Filterable, searchable, sortable table of battery events and anomalies."""

    FILTER_OPTIONS = [
        ("All events", "all"),
        ("All anomalies", "all_anomalies"),
        ("Abnormal decreases", "abnormal_decrease"),
        ("Abnormal increases (> +1%)", "abnormal_increase"),
        ("Normal decreases (-1%)", "normal_decrease"),
        ("Increases (+1% & abnormal)", "increase"),
        ("Charging changes", "charging_change"),
        ("Discharging / Charging events", "power_state_events"),
        ("AC changes", "ac_change"),
        ("Capacity changes", "capacity_change"),
        ("Sleep / Resume / Interruptions", "lifecycle"),
    ]

    EVIDENCE_OPTIONS = [
        ("All evidence", "all"),
        ("Capacity moved with %", CapacityEvidence.MOVED_WITH_PERCENT.value),
        ("Capacity did not move", CapacityEvidence.DID_NOT_MOVE.value),
        ("Capacity unavailable", CapacityEvidence.UNAVAILABLE.value),
    ]

    COLUMNS = [
        "Event ID",
        "Date",
        "Timestamp",
        "Previous %",
        "Current %",
        "Change",
        "Event Type",
        "Charging State",
        "AC State",
        "Anomaly Status",
        "After Gap",
        "Capacity Evidence",
    ]

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._events: list[dict[str, Any]] = []

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        controls = QtWidgets.QHBoxLayout()
        self.search_input = QtWidgets.QLineEdit()
        self.search_input.setPlaceholderText("Search event type, details, evidence, or %...")
        self.search_input.textChanged.connect(self._apply_filters)
        controls.addWidget(self.search_input, 2)

        self.type_combo = QtWidgets.QComboBox()
        for label, key in self.FILTER_OPTIONS:
            self.type_combo.addItem(label, key)
        self.type_combo.currentIndexChanged.connect(self._apply_filters)
        controls.addWidget(self.type_combo, 1)

        self.evidence_combo = QtWidgets.QComboBox()
        for label, key in self.EVIDENCE_OPTIONS:
            self.evidence_combo.addItem(label, key)
        self.evidence_combo.currentIndexChanged.connect(self._apply_filters)
        controls.addWidget(self.evidence_combo, 1)

        self.after_gap_checkbox = QtWidgets.QCheckBox("After gap only")
        self.after_gap_checkbox.stateChanged.connect(self._apply_filters)
        controls.addWidget(self.after_gap_checkbox)

        self.count_label = QtWidgets.QLabel("0 events")
        controls.addWidget(self.count_label)
        layout.addLayout(controls)

        self.table = QtWidgets.QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSortIndicator(0, QtCore.Qt.SortOrder.DescendingOrder)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table, 1)

    def set_events(self, events: list[dict[str, Any]]) -> None:
        self._events = list(events)
        self._apply_filters()

    def _matches_type(self, ev: dict[str, Any], filter_key: str) -> bool:
        et = ev.get("event_type") or ""
        if filter_key == "all":
            return True
        if filter_key == "all_anomalies":
            return et in (EventType.ABNORMAL_DECREASE.value, EventType.ABNORMAL_INCREASE.value)
        if filter_key == "increase":
            return et in (EventType.INCREASE.value, EventType.ABNORMAL_INCREASE.value)
        if filter_key == "power_state_events":
            return et in (EventType.CHARGING_CHANGE.value, EventType.AC_CHANGE.value)
        if filter_key == "lifecycle":
            return et in (EventType.SLEEP.value, EventType.RESUME.value, EventType.INTERRUPTION.value)
        return et == filter_key

    def _apply_filters(self) -> None:
        search = self.search_input.text().strip().lower()
        type_key = self.type_combo.currentData() or "all"
        evidence_key = self.evidence_combo.currentData() or "all"
        only_after_gap = self.after_gap_checkbox.isChecked()

        filtered: list[dict[str, Any]] = []
        for ev in self._events:
            if not self._matches_type(ev, type_key):
                continue
            if only_after_gap and not bool(ev.get("after_gap")):
                continue
            if evidence_key != "all" and (ev.get("capacity_evidence") or "") != evidence_key:
                continue
            if search:
                haystack = " ".join(
                    str(ev.get(k) or "")
                    for k in ("id", "ts_utc", "event_type", "prev_percent", "curr_percent", "capacity_evidence", "detail_json")
                ).lower()
                if search not in haystack:
                    continue
            filtered.append(ev)

        selected_event_id: Any = None
        selected_rows = self.table.selectionModel().selectedRows()
        if selected_rows:
            sel_item = self.table.item(selected_rows[0].row(), 0)
            if sel_item is not None:
                selected_event_id = sel_item.data(QtCore.Qt.ItemDataRole.UserRole)

        self.table.blockSignals(True)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(filtered))

        for row_idx, ev in enumerate(filtered):
            date_str, time_str = _format_local_date_time(str(ev.get("ts_utc", "")), ev.get("tz_offset_min"))
            et = str(ev.get("event_type") or "")
            is_anom = et in (EventType.ABNORMAL_DECREASE.value, EventType.ABNORMAL_INCREASE.value)
            is_normal = et == EventType.NORMAL_DECREASE.value
            is_inc = et == EventType.INCREASE.value

            chg_val = ev.get("charging")
            charging_str = NOT_AVAILABLE_TEXT if chg_val is None else ("Charging" if chg_val else "Not charging")
            ac_val = ev.get("ac_online")
            ac_str = NOT_AVAILABLE_TEXT if ac_val is None else ("AC Online" if ac_val else "On Battery")
            anom_status = "ANOMALY" if is_anom else ("Normal" if is_normal else "-")
            after_gap_str = "Yes" if ev.get("after_gap") else "No"
            evidence_str = ev.get("capacity_evidence") or NOT_AVAILABLE_TEXT

            prev_pct = ev.get("prev_percent")
            curr_pct = ev.get("curr_percent")
            delta = ev.get("change")

            id_item = _NumericSortItem(str(ev.get("id", "")))
            id_item.setData(QtCore.Qt.ItemDataRole.UserRole, ev.get("id") or 0)

            date_item = QtWidgets.QTableWidgetItem(date_str)
            ts_item = QtWidgets.QTableWidgetItem(time_str)
            ts_item.setData(QtCore.Qt.ItemDataRole.UserRole, ev.get("ts_utc", ""))

            prev_item = _NumericSortItem(str(prev_pct) if prev_pct is not None else NOT_AVAILABLE_TEXT)
            prev_item.setData(QtCore.Qt.ItemDataRole.UserRole, prev_pct if prev_pct is not None else -999)

            curr_item = _NumericSortItem(str(curr_pct) if curr_pct is not None else NOT_AVAILABLE_TEXT)
            curr_item.setData(QtCore.Qt.ItemDataRole.UserRole, curr_pct if curr_pct is not None else -999)

            delta_item = _NumericSortItem(
                f"{delta:+d}" if isinstance(delta, int) else (str(delta) if delta is not None else NOT_AVAILABLE_TEXT)
            )
            delta_item.setData(QtCore.Qt.ItemDataRole.UserRole, delta if delta is not None else 0)

            row_items = [
                id_item,
                date_item,
                ts_item,
                prev_item,
                curr_item,
                delta_item,
                QtWidgets.QTableWidgetItem(et),
                QtWidgets.QTableWidgetItem(charging_str),
                QtWidgets.QTableWidgetItem(ac_str),
                QtWidgets.QTableWidgetItem(anom_status),
                QtWidgets.QTableWidgetItem(after_gap_str),
                QtWidgets.QTableWidgetItem(str(evidence_str)),
            ]

            fg_color: QtGui.QColor | None = None
            bg_color: QtGui.QColor | None = None
            if is_anom:
                fg_color = QtGui.QColor("#ef4444")
                bg_color = QtGui.QColor(239, 68, 68, 28)
            elif is_normal:
                fg_color = QtGui.QColor("#22c55e")
            elif is_inc:
                fg_color = QtGui.QColor("#38bdf8")

            for col_idx, item in enumerate(row_items):
                if bg_color is not None:
                    item.setBackground(bg_color)
                if fg_color is not None and col_idx in (5, 6, 9):
                    item.setForeground(fg_color)
                self.table.setItem(row_idx, col_idx, item)

        self.table.setSortingEnabled(True)
        if selected_event_id is not None:
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 0)
                if it is not None and it.data(QtCore.Qt.ItemDataRole.UserRole) == selected_event_id:
                    self.table.selectRow(r)
                    break
        self.table.blockSignals(False)
        self.count_label.setText(f"{len(filtered)} / {len(self._events)} events")
