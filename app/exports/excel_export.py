"""OpenPyXL Excel workbook exporter with 6 worksheets, formatting, charts, and write-only large-data support."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import openpyxl
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.analytics.summary import compute_dashboard_summary
from app.anomaly_detection.explanation import explain_anomaly
from app.core.enums import NOT_AVAILABLE_TEXT
from app.database.queries import BatteryQueryRepository


EXCEL_MAX_DATA_ROWS = 1_048_575  # 1,048,576 total minus 1 header row
DEFAULT_WRITE_ONLY_THRESHOLD = 50_000


def _parse_local_naive_dt(ts_utc: str | None, tz_offset_min: int | None = 0) -> datetime | str:
    if not ts_utc:
        return NOT_AVAILABLE_TEXT
    try:
        iso = ts_utc[:-1] + "+00:00" if ts_utc.endswith("Z") else ts_utc
        dt = datetime.fromisoformat(iso)
        if tz_offset_min is not None:
            dt = dt.astimezone(timezone(timedelta(minutes=int(tz_offset_min))))
        return dt.replace(tzinfo=None)
    except Exception:
        return ts_utc


def _bool_label(val: Any, true_text: str, false_text: str) -> str:
    if val is None:
        return NOT_AVAILABLE_TEXT
    return true_text if bool(val) else false_text


def _val_or_na(val: Any) -> Any:
    return NOT_AVAILABLE_TEXT if val is None else val


def _val_or_empty(val: Any) -> Any:
    return "" if val is None else val


def _style_standard_sheet(
    ws: Worksheet,
    col_widths: list[int],
    row_count: int,
    date_cols: tuple[int, ...] = (),
) -> None:
    ws.freeze_panes = "A2"
    if row_count >= 1 and len(col_widths) >= 1:
        last_col = get_column_letter(len(col_widths))
        ws.auto_filter.ref = f"A1:{last_col}{row_count}"

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(color="F8FAFC", bold=True)
    for col_idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for col_idx in date_cols:
        for r in range(2, row_count + 1):
            c = ws.cell(row=r, column=col_idx)
            if isinstance(c.value, datetime):
                c.number_format = "yyyy-mm-dd hh:mm:ss"


def export_excel_workbook(
    db_path: Path,
    output_path: Path,
    start_utc: str | None = None,
    end_utc: str | None = None,
    write_only_threshold: int = DEFAULT_WRITE_ONLY_THRESHOLD,
    max_rows_per_sheet: int = EXCEL_MAX_DATA_ROWS,
    on_progress: Callable[[int, str], None] | None = None,
) -> Path:
    """Export BatteryWatch telemetry, events, anomalies, sessions, and summary to .xlsx.

    Switches to OpenPyXL write_only=True when sample count exceeds
    ``write_only_threshold`` and splits Raw Telemetry across continuation sheets
    if rows exceed ``max_rows_per_sheet``.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    repo = BatteryQueryRepository(db_path)

    samples = repo.get_samples(start_utc=start_utc, end_utc=end_utc)
    events = repo.get_events(start_utc=start_utc, end_utc=end_utc)
    anomalies = repo.get_anomalies(start_utc=start_utc, end_utc=end_utc)
    charging = repo.get_charging_sessions(start_utc=start_utc, end_utc=end_utc)
    discharging = repo.get_discharging_sessions(start_utc=start_utc, end_utc=end_utc)
    gaps = repo.get_gaps(start_utc=start_utc, end_utc=end_utc)
    sessions = repo.get_sessions()

    summary = compute_dashboard_summary(
        samples=samples,
        events=events,
        anomalies=anomalies,
        charging_sessions=charging,
        discharging_sessions=discharging,
        sessions=sessions if (start_utc is None and end_utc is None) else None,
    )

    use_write_only = len(samples) > write_only_threshold
    wb = openpyxl.Workbook(write_only=use_write_only)
    if not use_write_only:
        # Remove default sheet created in standard mode
        wb.remove(wb.active)

    if on_progress:
        on_progress(15, "Building Summary worksheet...")

    # 1. Summary
    ws_sum = wb.create_sheet("Summary")
    ws_sum.freeze_panes = "A2"
    sum_widths = [34, 34, 22, 18]
    for col_idx, width in enumerate(sum_widths, start=1):
        ws_sum.column_dimensions[get_column_letter(col_idx)].width = width

    mon_start = samples[0]["ts_utc"] if samples else NOT_AVAILABLE_TEXT
    mon_end = samples[-1]["ts_utc"] if samples else NOT_AVAILABLE_TEXT
    summary_rows = [
        ["Metric", "Value", "Kind", "Notes"],
        ["Range Start (UTC)", mon_start, "reported", ""],
        ["Range End (UTC)", mon_end, "reported", ""],
        [
            "Total Monitoring Duration (s)",
            _val_or_na(summary.total_monitoring_duration_s),
            "derived",
            "",
        ],
        ["Total Samples", summary.total_samples, "reported", "1-second polling cadence"],
        [
            "Total Percentage Changes",
            (summary.total_decreases + summary.total_increases)
            if (summary.total_decreases is not None and summary.total_increases is not None)
            else NOT_AVAILABLE_TEXT,
            "derived",
            "",
        ],
        ["Total Decreases", _val_or_na(summary.total_decreases), "derived", ""],
        ["Total Increases", _val_or_na(summary.total_increases), "derived", ""],
        ["Total Anomalies (-2%+)", summary.total_anomalies, "derived", "Strict rule, unsuppressed"],
        ["Highest Recorded %", _val_or_na(summary.highest_percent), "reported", "OS reported integer %"],
        ["Lowest Recorded %", _val_or_na(summary.lowest_percent), "reported", "OS reported integer %"],
        [
            "Average Discharge Rate (%/hr)",
            _val_or_na(summary.average_discharge_rate_pct_per_hr),
            "derived",
            "Completed discharging sessions",
        ],
        ["Battery Health (%)", _val_or_na(summary.battery_health_pct), "derived", "FullCharge / Design"],
        ["Total Charging Sessions", summary.total_charging_sessions, "derived", ""],
        ["Total Discharging Sessions", summary.total_discharging_sessions, "derived", ""],
        ["Total Monitoring Gaps", len(gaps), "reported", "Unmonitored intervals never interpolated"],
        [],
        ["Monitoring Gaps (Start UTC)", "End UTC", "Duration (s)", "Cause"],
    ]
    for g in gaps:
        summary_rows.append([g.get("gap_start_utc"), g.get("gap_end_utc"), g.get("duration_s"), g.get("cause")])

    for row in summary_rows:
        ws_sum.append(row)
    if not use_write_only:
        _style_standard_sheet(ws_sum, sum_widths, len(summary_rows))

    if on_progress:
        on_progress(35, "Writing Raw Telemetry worksheet...")

    # 2. Raw Telemetry (supports write_only and continuation sheets)
    raw_headers = [
        "Local Timestamp",
        "UTC Timestamp",
        "OS Percent (Reported)",
        "Derived Percent (Derived)",
        "Percent Source",
        "AC Status",
        "Charging State",
        "Discharging State",
        "Remaining Capacity (mWh)",
        "Full Charge Capacity (mWh)",
        "Design Capacity (mWh)",
        "Voltage (mV)",
        "Rate (mW)",
        "Current mA (Derived)",
        "Est Runtime s (Windows Estimate)",
        "Detail Age (ms)",
        "Read Latency (ms)",
        "Read Error",
    ]
    raw_widths = [20, 25, 18, 20, 22, 14, 15, 16, 22, 24, 20, 14, 14, 18, 28, 14, 16, 28]

    def _raw_row(s: dict[str, Any]) -> list[Any]:
        return [
            _parse_local_naive_dt(s.get("ts_utc"), s.get("tz_offset_min")),
            s.get("ts_utc", ""),
            _val_or_empty(s.get("percent")),
            _val_or_empty(s.get("derived_percent")),
            _val_or_na(s.get("percent_source")),
            _bool_label(s.get("ac_online"), "AC Online", "On Battery"),
            _bool_label(s.get("charging"), "Charging", "Not charging"),
            _bool_label(s.get("discharging"), "Discharging", "Not discharging"),
            _val_or_empty(s.get("remaining_mwh")),
            _val_or_empty(s.get("full_charge_mwh")),
            _val_or_empty(s.get("design_mwh")),
            _val_or_empty(s.get("voltage_mv")),
            _val_or_empty(s.get("rate_mw")),
            _val_or_empty(s.get("current_ma_derived")),
            _val_or_empty(s.get("est_runtime_sec")),
            _val_or_empty(s.get("wmi_age_ms")),
            _val_or_empty(s.get("read_latency_ms")),
            _val_or_empty(s.get("read_error")),
        ]

    max_rows = max(1, int(max_rows_per_sheet))
    sample_chunks = [samples[i : i + max_rows] for i in range(0, len(samples), max_rows)] or [[]]
    raw_sheets: list[tuple[Worksheet, int]] = []
    for idx, chunk in enumerate(sample_chunks, start=1):
        title = "Raw Telemetry" if idx == 1 else f"Raw Telemetry ({idx})"
        ws_raw = wb.create_sheet(title)
        ws_raw.freeze_panes = "A2"
        for col_idx, width in enumerate(raw_widths, start=1):
            ws_raw.column_dimensions[get_column_letter(col_idx)].width = width
        # Set auto_filter before appending rows so write-only mode preserves it
        ws_raw.auto_filter.ref = f"A1:{get_column_letter(len(raw_headers))}{len(chunk) + 1}"
        ws_raw.append(raw_headers)
        for s in chunk:
            ws_raw.append(_raw_row(s))
        if not use_write_only:
            _style_standard_sheet(ws_raw, raw_widths, len(chunk) + 1, date_cols=(1,))
        raw_sheets.append((ws_raw, len(chunk) + 1))

    if on_progress:
        on_progress(55, "Writing Battery Events worksheet...")

    # 3. Battery Events
    ws_ev = wb.create_sheet("Battery Events")
    ev_headers = [
        "Event ID",
        "Timestamp (UTC)",
        "Previous %",
        "Current %",
        "Change",
        "Classification",
        "Charging State",
        "AC State",
        "Elapsed (s)",
        "After Gap",
    ]
    ev_widths = [12, 24, 14, 14, 12, 22, 16, 14, 14, 12]
    for col_idx, width in enumerate(ev_widths, start=1):
        ws_ev.column_dimensions[get_column_letter(col_idx)].width = width
    ws_ev.freeze_panes = "A2"
    ws_ev.auto_filter.ref = f"A1:{get_column_letter(len(ev_headers))}{len(events) + 1}"
    ws_ev.append(ev_headers)
    for ev in events:
        ws_ev.append([
            ev.get("id"),
            ev.get("ts_utc"),
            _val_or_na(ev.get("prev_percent")),
            _val_or_na(ev.get("curr_percent")),
            _val_or_empty(ev.get("change")),
            ev.get("event_type"),
            _bool_label(ev.get("charging"), "Charging", "Not charging"),
            _bool_label(ev.get("ac_online"), "AC Online", "On Battery"),
            _val_or_empty(ev.get("elapsed_s")),
            "Yes" if ev.get("after_gap") else "No",
        ])
    if not use_write_only:
        _style_standard_sheet(ws_ev, ev_widths, len(events) + 1)
    if len(events) > 0:
        anom_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
        anom_font = Font(color="B91C1C", bold=True)
        ws_ev.conditional_formatting.add(
            f"A2:J{len(events) + 1}",
            FormulaRule(
                formula=['OR($F2="abnormal_decrease",$F2="abnormal_increase")'],
                fill=anom_fill,
                font=anom_font,
            ),
        )

    if on_progress:
        on_progress(70, "Writing Anomalies worksheet...")

    # 4. Anomalies
    ws_an = wb.create_sheet("Anomalies")
    an_headers = [
        "Anomaly ID",
        "Timestamp (UTC)",
        "Previous %",
        "Current %",
        "Difference (pts)",
        "Classification",
        "Capacity Evidence",
        "Charging State",
        "AC State",
        "Elapsed (s)",
        "After Gap",
        "Prev Remaining (mWh)",
        "Curr Remaining (mWh)",
        "Prev Full Charge (mWh)",
        "Curr Full Charge (mWh)",
        "Voltage (mV)",
        "Rate (mW)",
        "Explanation",
    ]
    an_widths = [12, 24, 14, 14, 16, 20, 26, 15, 14, 14, 12, 20, 20, 22, 22, 14, 14, 70]
    for col_idx, width in enumerate(an_widths, start=1):
        ws_an.column_dimensions[get_column_letter(col_idx)].width = width
    ws_an.freeze_panes = "A2"
    ws_an.auto_filter.ref = f"A1:{get_column_letter(len(an_headers))}{len(anomalies) + 1}"
    ws_an.append(an_headers)
    for a in anomalies:
        ws_an.append([
            a.get("id"),
            a.get("ts_utc"),
            a.get("prev_percent"),
            a.get("curr_percent"),
            a.get("drop_points"),
            a.get("classification"),
            _val_or_na(a.get("capacity_evidence")),
            _bool_label(a.get("charging"), "Charging", "Not charging"),
            _bool_label(a.get("ac_online"), "AC Online", "On Battery"),
            _val_or_empty(a.get("elapsed_s")),
            "Yes" if a.get("after_gap") else "No",
            _val_or_empty(a.get("prev_remaining_mwh")),
            _val_or_empty(a.get("curr_remaining_mwh")),
            _val_or_empty(a.get("prev_full_charge_mwh")),
            _val_or_empty(a.get("curr_full_charge_mwh")),
            _val_or_empty(a.get("voltage_mv")),
            _val_or_empty(a.get("rate_mw")),
            explain_anomaly(a).explanation_text,
        ])
    if not use_write_only:
        _style_standard_sheet(ws_an, an_widths, len(anomalies) + 1)
    if len(anomalies) > 0:
        hi_fill = PatternFill(start_color="FECACA", end_color="FECACA", fill_type="solid")
        ws_an.conditional_formatting.add(
            f"E2:E{len(anomalies) + 1}",
            CellIsRule(operator="notEqual", formula=["0"], fill=hi_fill),
        )

    if on_progress:
        on_progress(85, "Writing Charging & Discharging Sessions worksheets...")

    # 5. Charging Sessions
    ws_chg = wb.create_sheet("Charging Sessions")
    chg_headers = ["Session ID", "Start (UTC)", "End (UTC)", "Start %", "End %", "Duration (s)", "AC Info", "End Reason"]
    chg_widths = [12, 24, 24, 12, 12, 14, 18, 18]
    for col_idx, width in enumerate(chg_widths, start=1):
        ws_chg.column_dimensions[get_column_letter(col_idx)].width = width
    ws_chg.freeze_panes = "A2"
    ws_chg.auto_filter.ref = f"A1:H{len(charging) + 1}"
    ws_chg.append(chg_headers)
    for c in charging:
        ws_chg.append([
            c.get("id"),
            c.get("start_utc"),
            _val_or_na(c.get("end_utc")),
            _val_or_empty(c.get("start_percent")),
            _val_or_empty(c.get("end_percent")),
            _val_or_empty(c.get("duration_s")),
            _val_or_na(c.get("ac_info")),
            _val_or_na(c.get("end_reason")),
        ])
    if not use_write_only:
        _style_standard_sheet(ws_chg, chg_widths, len(charging) + 1)

    # 6. Discharging Sessions
    ws_dis = wb.create_sheet("Discharging Sessions")
    dis_headers = [
        "Session ID",
        "Start (UTC)",
        "End (UTC)",
        "Start %",
        "End %",
        "Duration (s)",
        "Observed Discharge Rate (%/hr)",
        "End Reason",
    ]
    dis_widths = [12, 24, 24, 12, 12, 14, 28, 18]
    for col_idx, width in enumerate(dis_widths, start=1):
        ws_dis.column_dimensions[get_column_letter(col_idx)].width = width
    ws_dis.freeze_panes = "A2"
    ws_dis.auto_filter.ref = f"A1:H{len(discharging) + 1}"
    ws_dis.append(dis_headers)
    for d in discharging:
        ws_dis.append([
            d.get("id"),
            d.get("start_utc"),
            _val_or_na(d.get("end_utc")),
            _val_or_empty(d.get("start_percent")),
            _val_or_empty(d.get("end_percent")),
            _val_or_empty(d.get("duration_s")),
            _val_or_empty(d.get("observed_rate_pct_per_hour")),
            _val_or_na(d.get("end_reason")),
        ])
    if not use_write_only:
        _style_standard_sheet(ws_dis, dis_widths, len(discharging) + 1)

    # Native Excel charts (placed on Summary sheet when rows exist and not write-only, or even in write-only)
    if len(samples) >= 2 and raw_sheets:
        first_raw_ws, first_raw_max_row = raw_sheets[0]
        chart_pct = LineChart()
        chart_pct.title = "Battery Percentage Over Time"
        chart_pct.y_axis.title = "Percentage (%)"
        chart_pct.x_axis.title = "Sample Time"
        chart_pct.height = 10
        chart_pct.width = 20
        data_ref = Reference(first_raw_ws, min_col=3, min_row=1, max_col=4, max_row=min(first_raw_max_row, 5000))
        cats_ref = Reference(first_raw_ws, min_col=1, min_row=2, max_row=min(first_raw_max_row, 5000))
        chart_pct.add_data(data_ref, titles_from_data=True)
        chart_pct.set_categories(cats_ref)
        ws_sum.add_chart(chart_pct, "F2")

    if len(anomalies) >= 1:
        chart_an = BarChart()
        chart_an.title = "Anomalies (Drop Points)"
        chart_an.y_axis.title = "Drop (pts)"
        chart_an.height = 10
        chart_an.width = 20
        an_data = Reference(ws_an, min_col=5, min_row=1, max_row=len(anomalies) + 1)
        an_cats = Reference(ws_an, min_col=2, min_row=2, max_row=len(anomalies) + 1)
        chart_an.add_data(an_data, titles_from_data=True)
        chart_an.set_categories(an_cats)
        ws_sum.add_chart(chart_an, "F22")

    if on_progress:
        on_progress(95, "Saving workbook...")
    wb.save(str(output_path))
    if on_progress:
        on_progress(100, f"Saved {output_path.name}")
    return output_path
