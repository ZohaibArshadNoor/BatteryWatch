"""Hardware battery interface probe for BatteryWatch Phase 0.

Probes all interfaces listed in BatteryWatch_SPEC.md section 4.1 on the local
Windows machine, measures latencies, checks whether administrator rights are
required, and prints a structured JSON summary to stdout.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any


def is_admin() -> bool:
    """Return True if the current process has Windows Administrator privileges."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 1. GetSystemPowerStatus
# ---------------------------------------------------------------------------
class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", wintypes.BYTE),
        ("BatteryFlag", wintypes.BYTE),
        ("BatteryLifePercent", wintypes.BYTE),
        ("SystemStatusFlag", wintypes.BYTE),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def probe_get_system_power_status(iterations: int = 10) -> dict[str, Any]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(SYSTEM_POWER_STATUS)]
    kernel32.GetSystemPowerStatus.restype = wintypes.BOOL

    latencies_ms: list[float] = []
    last_status = SYSTEM_POWER_STATUS()
    errors: list[str] = []

    for _ in range(iterations):
        status = SYSTEM_POWER_STATUS()
        t0 = time.perf_counter()
        ok = kernel32.GetSystemPowerStatus(ctypes.byref(status))
        dt_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(round(dt_ms, 4))
        if not ok:
            err = ctypes.get_last_error()
            errors.append(f"WinError {err}: {ctypes.FormatError(err)}")
        else:
            last_status = status

    return {
        "interface": "Win32 GetSystemPowerStatus (ctypes)",
        "available": len(errors) == 0,
        "admin_required": False,
        "errors": errors,
        "iterations": iterations,
        "latency_ms": {
            "first": latencies_ms[0] if latencies_ms else None,
            "min": min(latencies_ms) if latencies_ms else None,
            "avg": round(sum(latencies_ms) / len(latencies_ms), 4) if latencies_ms else None,
            "max": max(latencies_ms) if latencies_ms else None,
        },
        "values": {
            "ACLineStatus": last_status.ACLineStatus,
            "BatteryFlag": last_status.BatteryFlag,
            "BatteryLifePercent": None if last_status.BatteryLifePercent == 255 else last_status.BatteryLifePercent,
            "BatteryLifePercent_raw": last_status.BatteryLifePercent,
            "SystemStatusFlag": last_status.SystemStatusFlag,
            "BatteryLifeTime_sec": None if last_status.BatteryLifeTime == 0xFFFFFFFF else last_status.BatteryLifeTime,
            "BatteryLifeTime_raw": last_status.BatteryLifeTime,
            "BatteryFullLifeTime_sec": None if last_status.BatteryFullLifeTime == 0xFFFFFFFF else last_status.BatteryFullLifeTime,
            "BatteryFullLifeTime_raw": last_status.BatteryFullLifeTime,
        },
    }


# ---------------------------------------------------------------------------
# 2 & 3. WMI root\WMI and root\cimv2 via PowerShell CIM (cold + warm session)
# ---------------------------------------------------------------------------
def _run_ps(script: str, timeout_s: int = 20) -> tuple[int, str, str, float]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip(), round(dt_ms, 2)


def probe_wmi_classes() -> dict[str, Any]:
    ps_script = r"""
$ErrorActionPreference = 'Stop'
$results = @{}

$queries = @(
    @{ key = 'root\WMI:BatteryStatus'; ns = 'root\WMI'; cls = 'BatteryStatus' },
    @{ key = 'root\WMI:BatteryFullChargedCapacity'; ns = 'root\WMI'; cls = 'BatteryFullChargedCapacity' },
    @{ key = 'root\WMI:BatteryStaticData'; ns = 'root\WMI'; cls = 'BatteryStaticData' },
    @{ key = 'root\WMI:BatteryCycleCount'; ns = 'root\WMI'; cls = 'BatteryCycleCount' },
    @{ key = 'root\cimv2:Win32_Battery'; ns = 'root\cimv2'; cls = 'Win32_Battery' }
)

$session = New-CimSession
foreach ($q in $queries) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $items = @(Get-CimInstance -CimSession $session -Namespace $q.ns -ClassName $q.cls)
        $sw.Stop()
        $rows = @()
        foreach ($item in $items) {
            $obj = @{}
            foreach ($prop in $item.CimInstanceProperties) {
                $val = $prop.Value
                if ($val -is [byte[]]) {
                    $obj[$prop.Name] = [System.BitConverter]::ToString($val)
                } else {
                    $obj[$prop.Name] = $val
                }
            }
            $rows += $obj
        }
        $results[$q.key] = @{
            ok = $true
            elapsed_ms = [math]::Round($sw.Elapsed.TotalMilliseconds, 3)
            count = $rows.Count
            rows = $rows
            error = $null
        }
    } catch {
        $sw.Stop()
        $results[$q.key] = @{
            ok = $false
            elapsed_ms = [math]::Round($sw.Elapsed.TotalMilliseconds, 3)
            count = 0
            rows = @()
            error = $_.Exception.Message
        }
    }
}

# Measure 5 repeated BatteryStatus queries on the existing CIM session
$loop_ms = @()
for ($i = 0; $i -lt 5; $i++) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $null = Get-CimInstance -CimSession $session -Namespace 'root\WMI' -ClassName 'BatteryStatus'
        $sw.Stop()
        $loop_ms += [math]::Round($sw.Elapsed.TotalMilliseconds, 3)
    } catch {
        $sw.Stop()
    }
}
$results['_BatteryStatus_warm_loop_ms'] = $loop_ms
$session | Remove-CimSession
$results | ConvertTo-Json -Depth 6
"""
    rc, stdout, stderr, total_ms = _run_ps(ps_script, timeout_s=30)
    if rc != 0 or not stdout:
        return {
            "interface": "WMI (PowerShell CIM)",
            "available": False,
            "total_powershell_ms": total_ms,
            "returncode": rc,
            "stderr": stderr,
            "classes": {},
        }
    parsed = json.loads(stdout)
    return {
        "interface": "WMI (PowerShell CIM)",
        "available": True,
        "total_powershell_ms": total_ms,
        "classes": parsed,
    }


# ---------------------------------------------------------------------------
# 4. Battery Device IOCTL Interface (SetupAPI + DeviceIoControl)
# ---------------------------------------------------------------------------
class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_size_t),
    ]


class BATTERY_QUERY_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BatteryTag", wintypes.ULONG),
        ("InformationLevel", ctypes.c_int),
        ("AtRate", wintypes.LONG),
    ]


class BATTERY_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("Capabilities", wintypes.ULONG),
        ("Technology", ctypes.c_ubyte),
        ("Reserved", ctypes.c_ubyte * 3),
        ("Chemistry", ctypes.c_char * 4),
        ("DesignedCapacity", wintypes.ULONG),
        ("FullChargedCapacity", wintypes.ULONG),
        ("DefaultAlert1", wintypes.ULONG),
        ("DefaultAlert2", wintypes.ULONG),
        ("CriticalBias", wintypes.ULONG),
        ("CycleCount", wintypes.ULONG),
    ]


class BATTERY_WAIT_STATUS(ctypes.Structure):
    _fields_ = [
        ("BatteryTag", wintypes.ULONG),
        ("Timeout", wintypes.ULONG),
        ("PowerState", wintypes.ULONG),
        ("LowCapacity", wintypes.ULONG),
        ("HighCapacity", wintypes.ULONG),
    ]


class BATTERY_STATUS(ctypes.Structure):
    _fields_ = [
        ("PowerState", wintypes.ULONG),
        ("Capacity", wintypes.ULONG),
        ("Voltage", wintypes.ULONG),
        ("Rate", wintypes.LONG),
    ]


class BATTERY_MANUFACTURE_DATE(ctypes.Structure):
    _fields_ = [
        ("Day", ctypes.c_ubyte),
        ("Month", ctypes.c_ubyte),
        ("Year", wintypes.USHORT),
    ]


def probe_battery_ioctl(iterations: int = 5) -> dict[str, Any]:
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    DIGCF_PRESENT = 0x00000002
    DIGCF_DEVICEINTERFACE = 0x00000010
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3

    IOCTL_BATTERY_QUERY_TAG = 0x00294040
    IOCTL_BATTERY_QUERY_INFORMATION = 0x00294044
    IOCTL_BATTERY_QUERY_STATUS = 0x0029404C

    # GUID_DEVICE_BATTERY = {72631e54-78a4-11d0-bcf7-00aa00b7b32a}
    guid_battery = GUID(
        0x72631E54,
        0x78A4,
        0x11D0,
        (wintypes.BYTE * 8)(0xBC, 0xF7, 0x00, 0xAA, 0x00, 0xB7, 0xB3, 0x2A),
    )

    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD
    ]
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p

    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
        wintypes.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    ]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL

    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL

    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    kernel32.CreateFileW.restype = ctypes.c_void_p

    kernel32.DeviceIoControl.argtypes = [
        ctypes.c_void_p, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel32.DeviceIoControl.restype = wintypes.BOOL

    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL

    t_start = time.perf_counter()
    hdev = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid_battery), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if hdev == INVALID_HANDLE_VALUE or not hdev:
        err = ctypes.get_last_error()
        return {
            "interface": "Battery Device IOCTL (SetupAPI + DeviceIoControl)",
            "available": False,
            "error": f"SetupDiGetClassDevsW failed ({err}): {ctypes.FormatError(err)}",
        }

    devices: list[dict[str, Any]] = []
    try:
        idx = 0
        while True:
            did = SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                hdev, None, ctypes.byref(guid_battery), idx, ctypes.byref(did)
            ):
                break
            req_size = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), None, 0, ctypes.byref(req_size), None
            )
            buf = ctypes.create_string_buffer(req_size.value)
            # SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize is 8 on 64-bit, 6 on 32-bit
            cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cb_detail
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), buf, req_size.value, ctypes.byref(req_size), None
            ):
                idx += 1
                continue

            device_path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            handle = kernel32.CreateFileW(
                device_path,
                GENERIC_READ | GENERIC_WRITE,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                0,
                None,
            )
            if handle == INVALID_HANDLE_VALUE or not handle:
                err = ctypes.get_last_error()
                devices.append({
                    "index": idx,
                    "device_path": device_path,
                    "available": False,
                    "error": f"CreateFileW failed ({err}): {ctypes.FormatError(err)}",
                })
                idx += 1
                continue

            try:
                wait_timeout = wintypes.DWORD(0)
                tag = wintypes.ULONG(0)
                bytes_ret = wintypes.DWORD(0)
                ok_tag = kernel32.DeviceIoControl(
                    handle,
                    IOCTL_BATTERY_QUERY_TAG,
                    ctypes.byref(wait_timeout),
                    ctypes.sizeof(wait_timeout),
                    ctypes.byref(tag),
                    ctypes.sizeof(tag),
                    ctypes.byref(bytes_ret),
                    None,
                )
                if not ok_tag or tag.value == 0:
                    err = ctypes.get_last_error()
                    devices.append({
                        "index": idx,
                        "device_path": device_path,
                        "available": False,
                        "error": f"IOCTL_BATTERY_QUERY_TAG failed ({err}): {ctypes.FormatError(err)}",
                    })
                    idx += 1
                    continue

                bqi = BATTERY_QUERY_INFORMATION(tag.value, 0, 0)  # BatteryInformation = 0
                binfo = BATTERY_INFORMATION()
                ok_info = kernel32.DeviceIoControl(
                    handle,
                    IOCTL_BATTERY_QUERY_INFORMATION,
                    ctypes.byref(bqi),
                    ctypes.sizeof(bqi),
                    ctypes.byref(binfo),
                    ctypes.sizeof(binfo),
                    ctypes.byref(bytes_ret),
                    None,
                )

                def _query_wstr(level: int) -> str | None:
                    q = BATTERY_QUERY_INFORMATION(tag.value, level, 0)
                    wbuf = ctypes.create_unicode_buffer(256)
                    br = wintypes.DWORD(0)
                    if kernel32.DeviceIoControl(
                        handle,
                        IOCTL_BATTERY_QUERY_INFORMATION,
                        ctypes.byref(q),
                        ctypes.sizeof(q),
                        wbuf,
                        ctypes.sizeof(wbuf),
                        ctypes.byref(br),
                        None,
                    ):
                        return wbuf.value
                    return None

                def _query_ulong(level: int) -> int | None:
                    q = BATTERY_QUERY_INFORMATION(tag.value, level, 0)
                    val = wintypes.ULONG(0)
                    br = wintypes.DWORD(0)
                    if kernel32.DeviceIoControl(
                        handle,
                        IOCTL_BATTERY_QUERY_INFORMATION,
                        ctypes.byref(q),
                        ctypes.sizeof(q),
                        ctypes.byref(val),
                        ctypes.sizeof(val),
                        ctypes.byref(br),
                        None,
                    ):
                        return int(val.value)
                    return None

                mfg_date_str = None
                q_date = BATTERY_QUERY_INFORMATION(tag.value, 5, 0)  # BatteryManufactureDate = 5
                mdate = BATTERY_MANUFACTURE_DATE()
                if kernel32.DeviceIoControl(
                    handle,
                    IOCTL_BATTERY_QUERY_INFORMATION,
                    ctypes.byref(q_date),
                    ctypes.sizeof(q_date),
                    ctypes.byref(mdate),
                    ctypes.sizeof(mdate),
                    ctypes.byref(bytes_ret),
                    None,
                ):
                    mfg_date_str = f"{mdate.Year:04d}-{mdate.Month:02d}-{mdate.Day:02d}"

                status_latencies: list[float] = []
                last_bstatus = BATTERY_STATUS()
                status_err = None
                for _ in range(iterations):
                    bwait = BATTERY_WAIT_STATUS(tag.value, 0, 0, 0, 0)
                    bstatus = BATTERY_STATUS()
                    t0 = time.perf_counter()
                    ok_st = kernel32.DeviceIoControl(
                        handle,
                        IOCTL_BATTERY_QUERY_STATUS,
                        ctypes.byref(bwait),
                        ctypes.sizeof(bwait),
                        ctypes.byref(bstatus),
                        ctypes.sizeof(bstatus),
                        ctypes.byref(bytes_ret),
                        None,
                    )
                    status_latencies.append(round((time.perf_counter() - t0) * 1000.0, 4))
                    if ok_st:
                        last_bstatus = bstatus
                    else:
                        err = ctypes.get_last_error()
                        status_err = f"IOCTL_BATTERY_QUERY_STATUS failed ({err}): {ctypes.FormatError(err)}"

                devices.append({
                    "index": idx,
                    "device_path": device_path,
                    "available": ok_info and status_err is None,
                    "battery_tag": int(tag.value),
                    "status_error": status_err,
                    "status_query_latency_ms": {
                        "min": min(status_latencies) if status_latencies else None,
                        "avg": round(sum(status_latencies) / len(status_latencies), 4) if status_latencies else None,
                        "max": max(status_latencies) if status_latencies else None,
                    },
                    "information": {
                        "Capabilities": hex(binfo.Capabilities),
                        "Technology": binfo.Technology,
                        "Chemistry": binfo.Chemistry.decode("ascii", errors="replace"),
                        "DesignedCapacity_mWh": binfo.DesignedCapacity,
                        "FullChargedCapacity_mWh": binfo.FullChargedCapacity,
                        "DefaultAlert1_mWh": binfo.DefaultAlert1,
                        "DefaultAlert2_mWh": binfo.DefaultAlert2,
                        "CriticalBias_mWh": binfo.CriticalBias,
                        "CycleCount": binfo.CycleCount,
                        "DeviceName": _query_wstr(4),
                        "ManufactureName": _query_wstr(6),
                        "UniqueID": _query_wstr(7),
                        "SerialNumber": _query_wstr(8),
                        "ManufactureDate": mfg_date_str,
                        "Temperature_0_1K": _query_ulong(2),
                        "EstimatedTime_sec": _query_ulong(3),
                    } if ok_info else None,
                    "status": {
                        "PowerState_flags": hex(last_bstatus.PowerState),
                        "Capacity_mWh": None if last_bstatus.Capacity == 0xFFFFFFFF else last_bstatus.Capacity,
                        "Voltage_mV": None if last_bstatus.Voltage == 0xFFFFFFFF else last_bstatus.Voltage,
                        "Rate_mW": None if last_bstatus.Rate == -2147483648 else last_bstatus.Rate,  # BATTERY_UNKNOWN_RATE = 0x80000000
                        "Rate_raw": last_bstatus.Rate,
                    },
                })
            finally:
                kernel32.CloseHandle(handle)
            idx += 1
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)

    total_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
    return {
        "interface": "Battery Device IOCTL (SetupAPI + DeviceIoControl)",
        "available": any(d.get("available") for d in devices),
        "admin_required": False if any(d.get("available") for d in devices) else None,
        "total_discovery_and_read_ms": total_ms,
        "device_count": len(devices),
        "devices": devices,
    }


# ---------------------------------------------------------------------------
# 5. powercfg /batteryreport
# ---------------------------------------------------------------------------
def probe_powercfg_batteryreport() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmpdir:
        xml_path = os.path.join(tmpdir, "battery-report.xml")
        t0 = time.perf_counter()
        proc = subprocess.run(
            ["powercfg", "/batteryreport", "/xml", "/output", xml_path],
            capture_output=True,
            text=True,
            timeout=30,
        )
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if proc.returncode != 0 or not os.path.exists(xml_path):
            return {
                "interface": "powercfg /batteryreport /xml",
                "available": False,
                "elapsed_ms": dt_ms,
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
            }

        tree = ET.parse(xml_path)
        root = tree.getroot()
        # Strip namespaces for simpler traversal
        ns = ""
        if root.tag.startswith("{"):
            ns = root.tag.split("}")[0] + "}"

        batteries = []
        for bat in root.findall(f".//{ns}Battery"):
            batteries.append({
                "Id": bat.findtext(f"{ns}Id"),
                "Manufacturer": bat.findtext(f"{ns}Manufacturer"),
                "SerialNumber": bat.findtext(f"{ns}SerialNumber"),
                "ManufactureDate": bat.findtext(f"{ns}ManufactureDate"),
                "Chemistry": bat.findtext(f"{ns}Chemistry"),
                "DesignCapacity": bat.findtext(f"{ns}DesignCapacity"),
                "FullChargeCapacity": bat.findtext(f"{ns}FullChargeCapacity"),
                "CycleCount": bat.findtext(f"{ns}CycleCount"),
            })

        recent_usage = root.findall(f".//{ns}RecentUsage/{ns}UsageEntry")
        history_entries = root.findall(f".//{ns}History/{ns}HistoryEntry")

        return {
            "interface": "powercfg /batteryreport /xml",
            "available": True,
            "admin_required": False,
            "elapsed_ms": dt_ms,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "batteries": batteries,
            "recent_usage_count": len(recent_usage),
            "capacity_history_count": len(history_entries),
            "latest_capacity_history": [
                {
                    "StartDate": h.attrib.get("StartDate"),
                    "EndDate": h.attrib.get("EndDate"),
                    "FullChargeCapacity": h.attrib.get("FullChargeCapacity"),
                    "DesignCapacity": h.attrib.get("DesignCapacity"),
                    "CycleCount": h.attrib.get("CycleCount"),
                }
                for h in history_entries[-5:]
            ],
        }


def main() -> int:
    report = {
        "probed_utc": datetime.now(timezone.utc).isoformat(),
        "machine": {
            "platform": platform.platform(),
            "python_version": sys.version,
            "is_admin": is_admin(),
        },
        "interfaces": {
            "get_system_power_status": probe_get_system_power_status(),
            "wmi": probe_wmi_classes(),
            "battery_ioctl": probe_battery_ioctl(),
            "powercfg_batteryreport": probe_powercfg_batteryreport(),
        },
    }
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
