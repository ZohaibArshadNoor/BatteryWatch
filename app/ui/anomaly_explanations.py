"""UI section displaying each anomaly with its ID and evidence-based explanation."""

from __future__ import annotations

from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from app.anomaly_detection.explanation import explain_anomaly
from app.core.enums import NOT_AVAILABLE_TEXT


class _NumericItem(QtWidgets.QTableWidgetItem):
    """QTableWidgetItem sorting numerically via UserRole."""

    def __lt__(self, other: QtWidgets.QTableWidgetItem) -> bool:
        v1 = self.data(QtCore.Qt.ItemDataRole.UserRole)
        v2 = other.data(QtCore.Qt.ItemDataRole.UserRole)
        if v1 is not None and v2 is not None:
            try:
                return float(v1) < float(v2)
            except (TypeError, ValueError):
                pass
        return super().__lt__(other)


class AnomalyExplanationsWidget(QtWidgets.QWidget):
    """Master-detail view explaining why each Anomaly ID was flagged."""

    FILTER_OPTIONS = [
        ("All anomalies", "all"),
        ("Decrease while charging", "charging_decrease"),
        ("Drop > 1% (2+ points)", "drop_gt_1"),
        ("Increase > 1% (2+ points)", "increase_gt_1"),
    ]

    COLUMNS = [
        "Anomaly ID",
        "Event ID",
        "Timestamp (UTC)",
        "Change",
        "Triggered Rule",
        "Power State",
        "Capacity Evidence",
        "After Gap",
        "Explanation",
    ]

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._anomalies: list[dict[str, Any]] = []
        self._filtered: list[tuple[dict[str, Any], Any]] = []
        self._selected_anomaly_id: int | None = None

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        # Filter bar
        controls = QtWidgets.QHBoxLayout()
        self.search_input = QtWidgets.QLineEdit()
        self.search_input.setPlaceholderText("Search by Anomaly ID, Event ID, rule, or explanation...")
        self.search_input.textChanged.connect(self._apply_filters)
        controls.addWidget(self.search_input, 2)

        self.rule_combo = QtWidgets.QComboBox()
        for label, key in self.FILTER_OPTIONS:
            self.rule_combo.addItem(label, key)
        self.rule_combo.currentIndexChanged.connect(self._apply_filters)
        controls.addWidget(self.rule_combo, 1)

        self.after_gap_cb = QtWidgets.QCheckBox("After gap only")
        self.after_gap_cb.stateChanged.connect(self._apply_filters)
        controls.addWidget(self.after_gap_cb)

        self.count_label = QtWidgets.QLabel("0 anomalies")
        controls.addWidget(self.count_label)
        layout.addLayout(controls)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)

        # Master table
        self.table = QtWidgets.QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSortIndicator(0, QtCore.Qt.SortOrder.DescendingOrder)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        splitter.addWidget(self.table)

        # Detail explanation card
        detail_card = QtWidgets.QFrame()
        detail_card.setObjectName("Card")
        detail_layout = QtWidgets.QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(12, 10, 12, 10)
        detail_layout.setSpacing(6)

        self.detail_title = QtWidgets.QLabel("Select an anomaly row above to inspect its full explanation.")
        self.detail_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #ef4444;")
        self.detail_title.setWordWrap(True)
        detail_layout.addWidget(self.detail_title)

        self.detail_body = QtWidgets.QLabel("No anomaly selected.")
        self.detail_body.setWordWrap(True)
        detail_layout.addWidget(self.detail_body)

        self.detail_telemetry = QtWidgets.QLabel("")
        self.detail_telemetry.setObjectName("MutedLabel")
        self.detail_telemetry.setWordWrap(True)
        detail_layout.addWidget(self.detail_telemetry)

        splitter.addWidget(detail_card)
        splitter.setSizes([420, 170])
        layout.addWidget(splitter, 1)

    def set_anomalies(self, anomalies: list[dict[str, Any]]) -> None:
        self._anomalies = list(anomalies)
        self._apply_filters()

    def _matches_rule(self, row: dict[str, Any], rule_key: str) -> bool:
        if rule_key == "all":
            return True
        is_chg = row.get("charging") is True or row.get("charging") == 1
        pts = int(row.get("drop_points") or 0)
        is_inc = (
            str(row.get("classification") or "") == "abnormal_increase"
            or (
                row.get("curr_percent") is not None
                and row.get("prev_percent") is not None
                and int(row["curr_percent"]) > int(row["prev_percent"])
            )
        )
        if rule_key == "charging_decrease":
            return (not is_inc) and (is_chg or str(row.get("classification") or "") == "decrease_while_charging")
        if rule_key == "drop_gt_1":
            return (not is_inc) and pts >= 2
        if rule_key == "increase_gt_1":
            return is_inc
        return True

    def _apply_filters(self) -> None:
        search = self.search_input.text().strip().lower()
        rule_key = str(self.rule_combo.currentData() or "all")
        only_gap = self.after_gap_cb.isChecked()

        matched: list[tuple[dict[str, Any], Any]] = []
        for row in self._anomalies:
            if not self._matches_rule(row, rule_key):
                continue
            if only_gap and not bool(row.get("after_gap")):
                continue
            exp = explain_anomaly(row)
            if search:
                haystack = " ".join(
                    [
                        str(row.get("id") or ""),
                        str(row.get("event_id") or ""),
                        str(row.get("ts_utc") or ""),
                        f"{row.get('prev_percent')}%",
                        f"{row.get('curr_percent')}%",
                        exp.trigger_rule,
                        exp.power_state_text,
                        exp.explanation_text,
                    ]
                ).lower()
                if search not in haystack:
                    continue
            matched.append((row, exp))

        self._filtered = matched
        prev_selected = self._selected_anomaly_id

        self.table.blockSignals(True)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(matched))

        restore_row_idx: int | None = None
        for idx, (row, exp) in enumerate(matched):
            aid = row.get("id")
            if prev_selected is not None and aid == prev_selected:
                restore_row_idx = idx

            aid_item = _NumericItem(str(aid if aid is not None else ""))
            aid_item.setData(QtCore.Qt.ItemDataRole.UserRole, aid if aid is not None else 0)
            aid_item.setData(QtCore.Qt.ItemDataRole.UserRole + 1, idx)

            eid = row.get("event_id")
            eid_item = _NumericItem(str(eid if eid is not None else ""))
            eid_item.setData(QtCore.Qt.ItemDataRole.UserRole, eid if eid is not None else 0)

            ts_item = QtWidgets.QTableWidgetItem(str(row.get("ts_utc", "")))

            prev_p = row.get("prev_percent")
            curr_p = row.get("curr_percent")
            if prev_p is not None and curr_p is not None:
                delta = int(curr_p) - int(prev_p)
                sign_str = f"+{delta}%" if delta > 0 else f"{delta}%"
                chg_text = f"{prev_p}% -> {curr_p}% ({sign_str})"
                sort_mag = -abs(delta)
            else:
                pts = row.get("drop_points")
                chg_text = f"{prev_p}% -> {curr_p}% (-{pts}%)"
                sort_mag = -(int(pts) if pts is not None else 0)
            chg_item = _NumericItem(chg_text)
            chg_item.setData(QtCore.Qt.ItemDataRole.UserRole, sort_mag)

            rule_item = QtWidgets.QTableWidgetItem(exp.trigger_rule)
            power_item = QtWidgets.QTableWidgetItem(exp.power_state_text)
            evid_item = QtWidgets.QTableWidgetItem(str(row.get("capacity_evidence") or NOT_AVAILABLE_TEXT))
            gap_item = QtWidgets.QTableWidgetItem("Yes" if row.get("after_gap") else "No")
            exp_item = QtWidgets.QTableWidgetItem(exp.explanation_text)

            items = [
                aid_item,
                eid_item,
                ts_item,
                chg_item,
                rule_item,
                power_item,
                evid_item,
                gap_item,
                exp_item,
            ]
            bg = QtGui.QColor(239, 68, 68, 24)
            fg_red = QtGui.QColor("#ef4444")
            for c_idx, it in enumerate(items):
                it.setBackground(bg)
                if c_idx in (0, 3, 4):
                    it.setForeground(fg_red)
                self.table.setItem(idx, c_idx, it)

        self.table.setSortingEnabled(True)
        self.table.blockSignals(False)
        self.count_label.setText(f"{len(matched)} / {len(self._anomalies)} anomalies")

        if matched:
            target = 0
            if prev_selected is not None:
                for r in range(self.table.rowCount()):
                    it = self.table.item(r, 0)
                    if it is not None and it.data(QtCore.Qt.ItemDataRole.UserRole) == prev_selected:
                        target = r
                        break
            self.table.selectRow(target)
            self._show_detail_for_visual_row(target)
        else:
            self._selected_anomaly_id = None
            self.detail_title.setText("No anomalies detected in the selected time range.")
            self.detail_body.setText(
                "BatteryWatch flags an anomaly whenever battery percentage drops by more than 1%, "
                "increases by more than 1%, or decreases at all while actively charging."
            )
            self.detail_telemetry.setText("")

    def _on_selection_changed(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return
        self._show_detail_for_visual_row(selected[0].row())

    def _show_detail_for_visual_row(self, visual_row: int) -> None:
        aid_item = self.table.item(visual_row, 0)
        if aid_item is None:
            return
        orig_idx = aid_item.data(QtCore.Qt.ItemDataRole.UserRole + 1)
        if orig_idx is None or not (0 <= int(orig_idx) < len(self._filtered)):
            return
        row, exp = self._filtered[int(orig_idx)]
        self._selected_anomaly_id = row.get("id")

        id_label = f"Anomaly #{exp.anomaly_id}" if exp.anomaly_id is not None else "Anomaly"
        if exp.event_id is not None:
            id_label += f" (Event #{exp.event_id})"
        self.detail_title.setText(f"{id_label} — {exp.trigger_rule}")
        self.detail_body.setText(exp.explanation_text)

        def _fmt(val: Any, suffix: str = "") -> str:
            return NOT_AVAILABLE_TEXT if val is None else f"{val}{suffix}"

        self.detail_telemetry.setText(
            f"Power state: {exp.power_state_text}  |  "
            f"Remaining capacity: {_fmt(row.get('prev_remaining_mwh'), ' mWh')} -> {_fmt(row.get('curr_remaining_mwh'), ' mWh')}  |  "
            f"Full charge: {_fmt(row.get('prev_full_charge_mwh'), ' mWh')} -> {_fmt(row.get('curr_full_charge_mwh'), ' mWh')}  |  "
            f"Voltage: {_fmt(row.get('voltage_mv'), ' mV')}  |  "
            f"Rate: {_fmt(row.get('rate_mw'), ' mW')}"
        )
