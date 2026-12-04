"""Real Windows battery reader using GetSystemPowerStatus, Battery IOCTL, and WMI fallback."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import time
from typing import Any

from app.battery.interface import BatteryReader
from app.core.models import (
    BatteryReading,
    BatteryStaticInfo,
    compute_derived_current_ma,
    compute_derived_percent,
    utc_now_iso,
)


# ---------------------------------------------------------------------------
# Win32 / IOCTL ctypes structures and constants
# ---------------------------------------------------------------------------
class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", wintypes.BYTE),
        ("BatteryFlag", wintypes.BYTE),
        ("BatteryLifePercent", wintypes.BYTE),
        ("SystemStatusFlag", wintypes.BYTE),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_size_t),
    ]


class _BATTERY_QUERY_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BatteryTag", wintypes.ULONG),
        ("InformationLevel", ctypes.c_int),
        ("AtRate", wintypes.LONG),
    ]


class _BATTERY_INFORMATION(ctypes.Structure):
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


class _BATTERY_WAIT_STATUS(ctypes.Structure):
    _fields_ = [
        ("BatteryTag", wintypes.ULONG),
        ("Timeout", wintypes.ULONG),
        ("PowerState", wintypes.ULONG),
        ("LowCapacity", wintypes.ULONG),
        ("HighCapacity", wintypes.ULONG),
    ]


class _BATTERY_STATUS(ctypes.Structure):
    _fields_ = [
        ("PowerState", wintypes.ULONG),
        ("Capacity", wintypes.ULONG),
        ("Voltage", wintypes.ULONG),
        ("Rate", wintypes.LONG),
    ]


_DIGCF_PRESENT = 0x00000002
_DIGCF_DEVICEINTERFACE = 0x00000010
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_OPEN_EXISTING = 3

_IOCTL_BATTERY_QUERY_TAG = 0x00294040
_IOCTL_BATTERY_QUERY_INFORMATION = 0x00294044
_IOCTL_BATTERY_QUERY_STATUS = 0x0029404C

_BATTERY_POWER_ON_LINE = 0x00000001
_BATTERY_DISCHARGING = 0x00000002
_BATTERY_CHARGING = 0x00000004
_BATTERY_UNKNOWN_CAPACITY = 0xFFFFFFFF
_BATTERY_UNKNOWN_VOLTAGE = 0xFFFFFFFF
_BATTERY_UNKNOWN_RATE = -2147483648  # 0x80000000 signed


class WindowsBatteryReader(BatteryReader):
    """Reads live Windows battery telemetry without inventing missing fields.

    Primary sources (verified in Phase 0 on Dell XPS 15 7590, no admin needed):
    - ``GetSystemPowerStatus``: OS integer percent, AC status, charging flag,
      Windows estimated remaining runtime.
    - Battery Device IOCTL (``SetupAPI`` + ``DeviceIoControl``): live remaining
      capacity (mWh), full-charge capacity (mWh), design capacity (mWh),
      voltage (mV), signed charge/discharge rate (mW), and power state flags.
    - Optional ``root\\WMI`` fallback when IOCTL is unavailable.
    """

    def __init__(self, enable_wmi_fallback: bool = True) -> None:
        self._enable_wmi_fallback = enable_wmi_fallback
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        self._configure_win32_signatures()

        self._battery_handle: int | None = None
        self._battery_tag: int = 0
        self._device_path: str | None = None
        self._last_wmi_data: dict[str, Any] | None = None
        self._last_wmi_mono_ms: int | None = None

    def _configure_win32_signatures(self) -> None:
        k32 = self._kernel32
        k32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(_SYSTEM_POWER_STATUS)]
        k32.GetSystemPowerStatus.restype = wintypes.BOOL
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        ]
        k32.CreateFileW.restype = ctypes.c_void_p
        k32.DeviceIoControl.argtypes = [
            ctypes.c_void_p, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.DeviceIoControl.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = wintypes.BOOL

        sa = self._setupapi
        sa.SetupDiGetClassDevsW.argtypes = [
            ctypes.POINTER(_GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD,
        ]
        sa.SetupDiGetClassDevsW.restype = ctypes.c_void_p
        sa.SetupDiEnumDeviceInterfaces.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID),
            wintypes.DWORD, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
        ]
        sa.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
        sa.SetupDiGetDeviceInterfaceDetailW.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        sa.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
        sa.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
        sa.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

    def _read_system_power_status(self) -> tuple[dict[str, Any] | None, str | None]:
        status = _SYSTEM_POWER_STATUS()
        if not self._kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            err = ctypes.get_last_error()
            return None, f"GetSystemPowerStatus failed ({err}): {ctypes.FormatError(err)}"

        percent = None if status.BatteryLifePercent == 255 else int(status.BatteryLifePercent)
        ac_online: bool | None
        if status.ACLineStatus == 1:
            ac_online = True
        elif status.ACLineStatus == 0:
            ac_online = False
        else:
            ac_online = None

        charging: bool | None
        if status.BatteryFlag == 255:
            charging = None
        else:
            charging = bool(status.BatteryFlag & 0x08)

        est_runtime_sec = None if status.BatteryLifeTime == 0xFFFFFFFF else int(status.BatteryLifeTime)

        return {
            "percent": percent,
            "ac_online": ac_online,
            "charging": charging,
            "est_runtime_sec": est_runtime_sec,
            "raw": {
                "ACLineStatus": int(status.ACLineStatus),
                "BatteryFlag": int(status.BatteryFlag),
                "BatteryLifePercent": int(status.BatteryLifePercent),
                "SystemStatusFlag": int(status.SystemStatusFlag),
                "BatteryLifeTime": int(status.BatteryLifeTime),
                "BatteryFullLifeTime": int(status.BatteryFullLifeTime),
            },
        }, None

    def _close_ioctl_handle(self) -> None:
        if self._battery_handle is not None:
            try:
                self._kernel32.CloseHandle(self._battery_handle)
            except Exception:
                pass
            self._battery_handle = None
            self._battery_tag = 0

    def _ensure_ioctl_handle(self) -> tuple[int, int]:
        if self._battery_handle is not None and self._battery_tag != 0:
            return self._battery_handle, self._battery_tag

        self._close_ioctl_handle()
        guid_battery = _GUID(
            0x72631E54,
            0x78A4,
            0x11D0,
            (wintypes.BYTE * 8)(0xBC, 0xF7, 0x00, 0xAA, 0x00, 0xB7, 0xB3, 0x2A),
        )
        hdev = self._setupapi.SetupDiGetClassDevsW(
            ctypes.byref(guid_battery), None, None, _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE
        )
        if not hdev or hdev == _INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise OSError(err, f"SetupDiGetClassDevsW failed: {ctypes.FormatError(err)}")

        try:
            did = _SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA)
            if not self._setupapi.SetupDiEnumDeviceInterfaces(
                hdev, None, ctypes.byref(guid_battery), 0, ctypes.byref(did)
            ):
                err = ctypes.get_last_error()
                raise OSError(err, f"No battery device interface found ({err})")

            req_size = wintypes.DWORD(0)
            self._setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), None, 0, ctypes.byref(req_size), None
            )
            buf = ctypes.create_string_buffer(req_size.value)
            cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cb_detail
            if not self._setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), buf, req_size.value, ctypes.byref(req_size), None
            ):
                err = ctypes.get_last_error()
                raise OSError(err, f"SetupDiGetDeviceInterfaceDetailW failed ({err})")

            device_path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            handle = self._kernel32.CreateFileW(
                device_path,
                _GENERIC_READ | _GENERIC_WRITE,
                _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                None,
                _OPEN_EXISTING,
                0,
                None,
            )
            if not handle or handle == _INVALID_HANDLE_VALUE:
                err = ctypes.get_last_error()
                raise OSError(err, f"CreateFileW failed ({err}): {ctypes.FormatError(err)}")

            wait_timeout = wintypes.DWORD(0)
            tag = wintypes.ULONG(0)
            bytes_ret = wintypes.DWORD(0)
            ok = self._kernel32.DeviceIoControl(
                handle,
                _IOCTL_BATTERY_QUERY_TAG,
                ctypes.byref(wait_timeout),
                ctypes.sizeof(wait_timeout),
                ctypes.byref(tag),
                ctypes.sizeof(tag),
                ctypes.byref(bytes_ret),
                None,
            )
            if not ok or tag.value == 0:
                err = ctypes.get_last_error()
                self._kernel32.CloseHandle(handle)
                raise OSError(err, f"IOCTL_BATTERY_QUERY_TAG failed ({err}): {ctypes.FormatError(err)}")

            self._battery_handle = handle
            self._battery_tag = int(tag.value)
            self._device_path = device_path
            return handle, int(tag.value)
        finally:
            self._setupapi.SetupDiDestroyDeviceInfoList(hdev)

    def _query_ioctl_once(self) -> dict[str, Any]:
        handle, tag = self._ensure_ioctl_handle()
        bytes_ret = wintypes.DWORD(0)

        bqi = _BATTERY_QUERY_INFORMATION(tag, 0, 0)
        binfo = _BATTERY_INFORMATION()
        ok_info = self._kernel32.DeviceIoControl(
            handle,
            _IOCTL_BATTERY_QUERY_INFORMATION,
            ctypes.byref(bqi),
            ctypes.sizeof(bqi),
            ctypes.byref(binfo),
            ctypes.sizeof(binfo),
            ctypes.byref(bytes_ret),
            None,
        )
        if not ok_info:
            err = ctypes.get_last_error()
            raise OSError(err, f"IOCTL_BATTERY_QUERY_INFORMATION failed ({err}): {ctypes.FormatError(err)}")

        bwait = _BATTERY_WAIT_STATUS(tag, 0, 0, 0, 0)
        bstatus = _BATTERY_STATUS()
        ok_status = self._kernel32.DeviceIoControl(
            handle,
            _IOCTL_BATTERY_QUERY_STATUS,
            ctypes.byref(bwait),
            ctypes.sizeof(bwait),
            ctypes.byref(bstatus),
            ctypes.sizeof(bstatus),
            ctypes.byref(bytes_ret),
            None,
        )
        if not ok_status:
            err = ctypes.get_last_error()
            raise OSError(err, f"IOCTL_BATTERY_QUERY_STATUS failed ({err}): {ctypes.FormatError(err)}")

        remaining_mwh = None if bstatus.Capacity == _BATTERY_UNKNOWN_CAPACITY else int(bstatus.Capacity)
        voltage_mv = None if bstatus.Voltage == _BATTERY_UNKNOWN_VOLTAGE else int(bstatus.Voltage)
        rate_mw = None if bstatus.Rate == _BATTERY_UNKNOWN_RATE else int(bstatus.Rate)

        design_mwh = int(binfo.DesignedCapacity) if binfo.DesignedCapacity > 0 else None
        full_charge_mwh = int(binfo.FullChargedCapacity) if binfo.FullChargedCapacity > 0 else None

        pstate = int(bstatus.PowerState)
        return {
            "remaining_mwh": remaining_mwh,
            "full_charge_mwh": full_charge_mwh,
            "design_mwh": design_mwh,
            "voltage_mv": voltage_mv,
            "rate_mw": rate_mw,
            "ac_online": bool(pstate & _BATTERY_POWER_ON_LINE),
            "charging": bool(pstate & _BATTERY_CHARGING),
            "discharging": bool(pstate & _BATTERY_DISCHARGING),
            "raw": {
                "tag": tag,
                "PowerState": pstate,
                "Capacity": int(bstatus.Capacity),
                "Voltage": int(bstatus.Voltage),
                "Rate": int(bstatus.Rate),
                "DesignedCapacity": int(binfo.DesignedCapacity),
                "FullChargedCapacity": int(binfo.FullChargedCapacity),
                "CycleCount": int(binfo.CycleCount),
            },
        }

    def _read_ioctl(self) -> tuple[dict[str, Any] | None, str | None]:
        try:
            return self._query_ioctl_once(), None
        except OSError:
            # Handle/tag can invalidate across sleep, AC plug, or battery reset; retry once cleanly.
            self._close_ioctl_handle()
            try:
                return self._query_ioctl_once(), None
            except Exception as exc:
                return None, f"IOCTL failed: {exc}"
        except Exception as exc:
            self._close_ioctl_handle()
            return None, f"IOCTL error: {exc}"

    def _read_wmi_fallback(self) -> tuple[dict[str, Any] | None, str | None]:
        if not self._enable_wmi_fallback:
            return None, None
        try:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore

            pythoncom.CoInitialize()
            try:
                locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
                svc = locator.ConnectServer(".", r"root\WMI")
                statuses = list(svc.ExecQuery("SELECT * FROM BatteryStatus"))
                full_caps = list(svc.ExecQuery("SELECT * FROM BatteryFullChargedCapacity"))
                if not statuses:
                    return None, "WMI BatteryStatus returned no rows"
                st = statuses[0]
                full_cap = int(full_caps[0].FullChargedCapacity) if full_caps else None

                charge_rate = getattr(st, "ChargeRate", None)
                discharge_rate = getattr(st, "DischargeRate", None)
                rate_mw: int | None = None
                if charge_rate and int(charge_rate) > 0:
                    rate_mw = int(charge_rate)
                elif discharge_rate and int(discharge_rate) > 0:
                    rate_mw = -int(discharge_rate)
                elif charge_rate == 0 and discharge_rate == 0:
                    rate_mw = 0

                rem = getattr(st, "RemainingCapacity", None)
                volt = getattr(st, "Voltage", None)
                return {
                    "remaining_mwh": int(rem) if rem is not None else None,
                    "full_charge_mwh": full_cap,
                    "design_mwh": None,
                    "voltage_mv": int(volt) if volt is not None else None,
                    "rate_mw": rate_mw,
                    "ac_online": bool(st.PowerOnline),
                    "charging": bool(st.Charging),
                    "discharging": bool(st.Discharging),
                    "raw": {
                        "RemainingCapacity": rem,
                        "FullChargedCapacity": full_cap,
                        "Voltage": volt,
                        "ChargeRate": charge_rate,
                        "DischargeRate": discharge_rate,
                        "PowerOnline": bool(st.PowerOnline),
                        "Charging": bool(st.Charging),
                        "Discharging": bool(st.Discharging),
                    },
                }, None
            finally:
                pythoncom.CoUninitialize()
        except Exception as exc:
            return None, f"WMI fallback error: {exc}"

    def _query_ioctl_wstring(self, handle: int, tag: int, level: int) -> str | None:
        q = _BATTERY_QUERY_INFORMATION(tag, level, 0)
        wbuf = ctypes.create_unicode_buffer(256)
        br = wintypes.DWORD(0)
        if self._kernel32.DeviceIoControl(
            handle,
            _IOCTL_BATTERY_QUERY_INFORMATION,
            ctypes.byref(q),
            ctypes.sizeof(q),
            wbuf,
            ctypes.sizeof(wbuf),
            ctypes.byref(br),
            None,
        ):
            val = wbuf.value.strip()
            return val or None
        return None

    def read_static_info(self) -> BatteryStaticInfo | None:
        try:
            handle, tag = self._ensure_ioctl_handle()
            bqi = _BATTERY_QUERY_INFORMATION(tag, 0, 0)
            binfo = _BATTERY_INFORMATION()
            br = wintypes.DWORD(0)
            if not self._kernel32.DeviceIoControl(
                handle,
                _IOCTL_BATTERY_QUERY_INFORMATION,
                ctypes.byref(bqi),
                ctypes.sizeof(bqi),
                ctypes.byref(binfo),
                ctypes.sizeof(binfo),
                ctypes.byref(br),
                None,
            ):
                return None
            return BatteryStaticInfo(
                device_name=self._query_ioctl_wstring(handle, tag, 4),
                manufacturer=self._query_ioctl_wstring(handle, tag, 6),
                unique_id=self._query_ioctl_wstring(handle, tag, 7),
                serial_number=self._query_ioctl_wstring(handle, tag, 8),
                chemistry=binfo.Chemistry.decode("ascii", errors="replace").strip() or None,
                design_mwh=int(binfo.DesignedCapacity) if binfo.DesignedCapacity > 0 else None,
                full_charge_mwh=int(binfo.FullChargedCapacity) if binfo.FullChargedCapacity > 0 else None,
                cycle_count=int(binfo.CycleCount),
                source="IOCTL",
            )
        except Exception:
            return None

    def read(self) -> BatteryReading:
        t0 = time.perf_counter()
        mono_ms = int(time.monotonic() * 1000)
        ts_utc, tz_offset_min = utc_now_iso()

        errors: list[str] = []
        raw_payload: dict[str, Any] = {}

        sps, sps_err = self._read_system_power_status()
        if sps_err:
            errors.append(sps_err)
        if sps:
            raw_payload["GetSystemPowerStatus"] = sps["raw"]

        ioctl, ioctl_err = self._read_ioctl()
        detail_source = None
        wmi_age_ms: int | None = None
        if ioctl is not None:
            detail_source = ioctl
            wmi_age_ms = 0
            raw_payload["IOCTL"] = ioctl["raw"]
        else:
            if ioctl_err:
                errors.append(ioctl_err)
            wmi_data, wmi_err = self._read_wmi_fallback()
            if wmi_data is not None:
                detail_source = wmi_data
                wmi_age_ms = 0
                raw_payload["WMI"] = wmi_data["raw"]
            elif wmi_err:
                errors.append(wmi_err)

        percent = sps["percent"] if sps else None
        percent_source = "GetSystemPowerStatus" if (sps and percent is not None) else None

        ac_online = (
            sps["ac_online"]
            if (sps and sps["ac_online"] is not None)
            else (detail_source["ac_online"] if detail_source else None)
        )
        charging = (
            detail_source["charging"]
            if detail_source is not None
            else (sps["charging"] if sps else None)
        )
        discharging = detail_source["discharging"] if detail_source is not None else (
            (not charging and ac_online is False) if (charging is not None and ac_online is not None) else None
        )

        remaining_mwh = detail_source["remaining_mwh"] if detail_source else None
        full_charge_mwh = detail_source["full_charge_mwh"] if detail_source else None
        design_mwh = detail_source["design_mwh"] if detail_source else None
        voltage_mv = detail_source["voltage_mv"] if detail_source else None
        rate_mw = detail_source["rate_mw"] if detail_source else None

        derived_percent = compute_derived_percent(remaining_mwh, full_charge_mwh)
        current_ma_derived = compute_derived_current_ma(rate_mw, voltage_mv)
        est_runtime_sec = sps["est_runtime_sec"] if sps else None

        read_latency_ms = int(round((time.perf_counter() - t0) * 1000.0))

        return BatteryReading(
            ts_utc=ts_utc,
            tz_offset_min=tz_offset_min,
            mono_ms=mono_ms,
            percent=percent,
            percent_source=percent_source,
            ac_online=ac_online,
            charging=charging,
            discharging=discharging,
            remaining_mwh=remaining_mwh,
            full_charge_mwh=full_charge_mwh,
            design_mwh=design_mwh,
            derived_percent=derived_percent,
            voltage_mv=voltage_mv,
            rate_mw=rate_mw,
            current_ma_derived=current_ma_derived,
            est_runtime_sec=est_runtime_sec,
            wmi_age_ms=wmi_age_ms,
            read_latency_ms=read_latency_ms,
            read_error="; ".join(errors) if errors else None,
            raw_json=json.dumps(raw_payload, separators=(",", ":")) if raw_payload else None,
        )

    def close(self) -> None:
        self._close_ioctl_handle()
