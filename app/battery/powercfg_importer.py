"""One-off session-start importer for Windows `powercfg /batteryreport /xml`."""

from __future__ import annotations

from datetime import datetime, timezone
import os
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from app.core.models import (
    BatteryStaticInfo,
    PowerCfgCapacityRecord,
    PowerCfgReport,
    format_utc_iso,
)


def _parse_int(text: str | None) -> int | None:
    if text is None or text.strip() == "":
        return None
    try:
        return int(text.strip())
    except ValueError:
        return None


def parse_battery_report_xml(xml_content: str, imported_utc: str | None = None) -> PowerCfgReport:
    """Parse XML output produced by `powercfg /batteryreport /xml`."""
    ts = imported_utc or format_utc_iso(datetime.now(timezone.utc))
    root = ET.fromstring(xml_content)
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    static_info: BatteryStaticInfo | None = None
    batteries = root.findall(f".//{ns}Battery")
    if batteries:
        bat = batteries[0]
        mfg_date = (bat.findtext(f"{ns}ManufactureDate") or "").strip() or None
        static_info = BatteryStaticInfo(
            device_name=(bat.findtext(f"{ns}Id") or "").strip() or None,
            manufacturer=(bat.findtext(f"{ns}Manufacturer") or "").strip() or None,
            serial_number=(bat.findtext(f"{ns}SerialNumber") or "").strip() or None,
            chemistry=(bat.findtext(f"{ns}Chemistry") or "").strip() or None,
            design_mwh=_parse_int(bat.findtext(f"{ns}DesignCapacity")),
            full_charge_mwh=_parse_int(bat.findtext(f"{ns}FullChargeCapacity")),
            cycle_count=_parse_int(bat.findtext(f"{ns}CycleCount")),
            manufacture_date=mfg_date,
            source="powercfg",
        )

    history: list[PowerCfgCapacityRecord] = []
    for entry in root.findall(f".//{ns}History/{ns}HistoryEntry"):
        history.append(
            PowerCfgCapacityRecord(
                start_date=entry.attrib.get("StartDate", ""),
                end_date=entry.attrib.get("EndDate", ""),
                design_mwh=_parse_int(entry.attrib.get("DesignCapacity")),
                full_charge_mwh=_parse_int(entry.attrib.get("FullChargeCapacity")),
                cycle_count=_parse_int(entry.attrib.get("CycleCount")),
            )
        )

    recent_usage_count = len(root.findall(f".//{ns}RecentUsage/{ns}UsageEntry"))
    return PowerCfgReport(
        imported_utc=ts,
        static_info=static_info,
        history=history,
        recent_usage_count=recent_usage_count,
        raw_summary={
            "battery_count": len(batteries),
            "history_count": len(history),
            "recent_usage_count": recent_usage_count,
        },
    )


class PowerCfgImporter:
    """Runs `powercfg /batteryreport /xml` once and parses its report safely."""

    def import_report(self, timeout_s: float = 20.0) -> PowerCfgReport:
        """Execute `powercfg` into a temporary file and return a PowerCfgReport."""
        ts = format_utc_iso(datetime.now(timezone.utc))
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                xml_path = os.path.join(tmpdir, "battery-report.xml")
                proc = subprocess.run(
                    ["powercfg", "/batteryreport", "/xml", "/output", xml_path],
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode != 0 or not os.path.exists(xml_path):
                    err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
                    return PowerCfgReport(imported_utc=ts, error=f"powercfg failed: {err}")
                with open(xml_path, "r", encoding="utf-8") as fh:
                    xml_content = fh.read()
                return parse_battery_report_xml(xml_content, imported_utc=ts)
        except Exception as exc:
            return PowerCfgReport(imported_utc=ts, error=f"powercfg import error: {exc}")
