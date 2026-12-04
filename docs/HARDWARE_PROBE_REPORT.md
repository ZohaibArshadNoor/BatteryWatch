# Hardware Battery Probe Report

- **Machine**: Dell Inc. XPS 15 7590 (`DESKTOP-AB5IDK2`)
- **OS**: Windows 10 (`Windows-10-10.0.19045-SP0` / Microsoft Windows NT 10.0.19045.0)
- **Python**: `3.15.2` (64-bit AMD64)
- **Administrator Privileges**: `False` (standard user session)
- **Probe Script**: `scripts/probe_battery.py`
- **Probe Timestamp (UTC)**: `2026-12-04T17:46:48.315806+00:00` (with an initial verification run at `2026-12-04T17:46:20.507276+00:00`)

---

## 1. Summary Table

| Interface | Status | Admin Required? | Observed Latency | Key Values Returned |
| --- | --- | --- | --- | --- |
| `GetSystemPowerStatus` (`ctypes` / `kernel32`) | **Available** | No | 0.009 ms avg (0.0455 ms first) | `BatteryLifePercent=35` (34 on run 1), `ACLineStatus=1`, `BatteryFlag=8` (charging), `BatteryLifeTime=None` (raw `4294967295` on AC) |
| `Battery Device IOCTL` (`SetupAPI` + `DeviceIoControl`) | **Available** | No | 4.362 ms total discovery + info + 5 status reads; **0.0758 ms avg** per status read | `DesignedCapacity=91200 mWh`, `FullChargedCapacity=73690 mWh`, `Capacity=25639 mWh`, `Voltage=12327 mV`, `Rate=+32558 mW`, `Chemistry=LION`, `DeviceName=DELL 5XJ28`, `ManufactureName=LGC-LGC8.33`, `SerialNumber=1210`, `CycleCount=0` |
| WMI `root\WMI:BatteryStatus` | **Available** | No | 69.407–122.465 ms first query; 2.084–6.409 ms warm CIM session (~2.8–3.8 s if cold PowerShell) | `RemainingCapacity=25559 mWh`, `Voltage=12345 mV`, `ChargeRate=38122 mW`, `DischargeRate=0 mW`, `PowerOnline=True`, `Charging=True`, `Discharging=False`, `Critical=False` |
| WMI `root\WMI:BatteryFullChargedCapacity` | **Available** | No | 3.754–9.49 ms (warm CIM session) | `FullChargedCapacity=73690 mWh`, `InstanceName=ACPI\PNP0C0A\1_0` |
| WMI `root\WMI:BatteryCycleCount` | **Available** | No | 3.263–11.332 ms (warm CIM session) | `CycleCount=0` (firmware reports 0) |
| WMI `root\WMI:BatteryStaticData` | **Failed** | No (`Generic failure`, not access denied) | 42.836–80.62 ms | Error: `Generic failure` (likely unsupported optional ACPI field such as `ManufactureDate`, which is also `None`/empty via IOCTL and `powercfg`) |
| WMI `root\cimv2:Win32_Battery` | **Available** | No | 27.114–37.58 ms (warm CIM session) | `EstimatedChargeRemaining=34` (lagged vs `GetSystemPowerStatus` 35 on run 2), `BatteryStatus=2` (AC), `DesignVoltage=12327 mV`, `EstimatedRunTime=71582788` (AC sentinel), `FullChargeCapacity=None`, `DesignCapacity=None` |
| `powercfg /batteryreport /xml` | **Available** | No | 115.69–155.24 ms | Static battery metadata (`DELL 5XJ28`, `LGC-LGC8.33`, `DesignCapacity=91200`, `FullChargeCapacity=73690`, `CycleCount=0`), 55 recent usage entries, 7 daily capacity history entries |

---

## 2. Detailed Findings Per Interface

### 2.1 Win32 `GetSystemPowerStatus` (`ctypes`)
- **Result**: Success (`available: true`, 0 errors across 10 iterations).
- **Latency**:
  - Run 1: first `0.0269 ms`, min `0.0038 ms`, avg `0.0069 ms`, max `0.0269 ms`.
  - Run 2: first `0.0455 ms`, min `0.0042 ms`, avg `0.0090 ms`, max `0.0455 ms`.
- **Observed Values (Run 2)**:
  - `ACLineStatus`: `1` (AC online)
  - `BatteryFlag`: `8` (charging)
  - `BatteryLifePercent`: `35` (integer %)
  - `SystemStatusFlag`: `0` (Battery Saver off)
  - `BatteryLifeTime_sec`: `None` (raw `4294967295` / `0xFFFFFFFF`, unknown/on AC)
  - `BatteryFullLifeTime_sec`: `None` (raw `4294967295` / `0xFFFFFFFF`)
- **Suitability**: Trivial overhead (< 0.05 ms). Ideal for 1-second polling.

### 2.2 WMI `root\WMI`
Probed via a single `New-CimSession` in PowerShell (total PowerShell process time `2798.81 ms` on Run 1, `3814.70 ms` on Run 2; per-class times measured inside the CIM session):
- **`BatteryStatus`**:
  - Available without admin.
  - First query inside session: `69.407 ms` (Run 2) / `122.465 ms` (Run 1).
  - Subsequent warm loop (5 iterations): `4.05, 2.603, 2.084, 2.162, 2.12 ms` (Run 2); `6.409, 3.058, 3.326, 2.558, 2.289 ms` (Run 1).
  - Run 2 values: `InstanceName="ACPI\PNP0C0A\1_0"`, `Tag=1`, `PowerOnline=True`, `Charging=True`, `Discharging=False`, `Critical=False`, `RemainingCapacity=25559` mWh, `Voltage=12345` mV, `ChargeRate=38122` mW, `DischargeRate=0` mW.
- **`BatteryFullChargedCapacity`**:
  - Available without admin (`3.754 ms` / `9.49 ms`).
  - Value: `FullChargedCapacity=73690` mWh.
- **`BatteryCycleCount`**:
  - Available without admin (`3.263 ms` / `11.332 ms`).
  - Value: `CycleCount=0` (reported as 0 by Dell/LGC firmware).
- **`BatteryStaticData`**:
  - **Failed** (`ok: false`, `elapsed_ms: 42.836–80.62`, error: `Generic failure`).
  - Note: Does not report `Access denied`; this is an ACPI/WMI provider failure for the full static struct on this BIOS/battery driver, likely because `ManufactureDate` is absent. All static fields are instead available via Battery Device IOCTL and `powercfg`.

### 2.3 WMI `root\cimv2:Win32_Battery`
- Available without admin (`27.114–37.58 ms`).
- Values (Run 2):
  - `Name`: `"DELL 5XJ28"`
  - `DeviceID`: `"1210LGC-LGC8.33DELL 5XJ28"`
  - `EstimatedChargeRemaining`: `34` (note: lagged by 1 point behind `GetSystemPowerStatus`'s `35` at that moment)
  - `BatteryStatus`: `2` (The system has access to AC)
  - `DesignVoltage`: `12327` mV
  - `EstimatedRunTime`: `71582788` (Windows sentinel value `0x4444444` minutes when on AC)
  - `FullChargeCapacity`: `None`
  - `DesignCapacity`: `None`
- **Suitability**: Useful only as a coarse secondary cross-check; slower and missing capacity fields.

### 2.4 Battery Device IOCTL (`SetupAPI` + `DeviceIoControl`)
- Available without admin (`available: true`, `admin_required: false`).
- Device path: `\\?\acpi#pnp0c0a#1#{72631e54-78a4-11d0-bcf7-00aa00b7b32a}`, `battery_tag: 1`.
- **Latency**:
  - Total device discovery + static info + 5 status queries: `4.362 ms` (Run 2) / `4.964 ms` (Run 1).
  - Warm `IOCTL_BATTERY_QUERY_STATUS` latency (5 iterations): min `0.0615 ms`, avg `0.0758 ms`, max `0.1024 ms` (Run 2); min `0.0235 ms`, avg `0.0311 ms`, max `0.0483 ms` (Run 1).
- **Static Information (`IOCTL_BATTERY_QUERY_INFORMATION`)**:
  - `DesignedCapacity_mWh`: `91200`
  - `FullChargedCapacity_mWh`: `73690`
  - `DefaultAlert1_mWh`: `2759`
  - `DefaultAlert2_mWh`: `9120`
  - `CriticalBias_mWh`: `0`
  - `Chemistry`: `"LION"`
  - `DeviceName`: `"DELL 5XJ28"`
  - `ManufactureName`: `"LGC-LGC8.33"`
  - `SerialNumber`: `"1210"`
  - `UniqueID`: `"1210LGC-LGC8.33DELL 5XJ28"`
  - `CycleCount`: `0`
  - `ManufactureDate`: `None` (query returns false)
  - `Temperature_0_1K`: `None` (query returns false)
  - `EstimatedTime_sec`: `4294967295` (`0xFFFFFFFF`, unknown/on AC)
- **Live Status (`IOCTL_BATTERY_QUERY_STATUS`)**:
  - `PowerState_flags`: `0x5` (`BATTERY_POWER_ON_LINE = 0x1` | `BATTERY_CHARGING = 0x4`)
  - `Capacity_mWh`: `25639`
  - `Voltage_mV`: `12327`
  - `Rate_mW`: `32558` (signed; positive = charging, negative = discharging)
- **Suitability**: Extremely fast (< 0.1 ms), zero COM/PowerShell overhead, zero admin rights, and provides `DesignedCapacity` and `FullChargedCapacity` plus live `Capacity_mWh`, `Voltage_mV`, and `Rate_mW` directly at 1-second cadence with no carried-forward staleness needed.

### 2.5 `powercfg /batteryreport /xml`
- Available without admin (`elapsed_ms: 115.69–155.24 ms`, `returncode: 0`).
- Returned battery metadata (`DELL 5XJ28`, `LGC-LGC8.33`, `DesignCapacity=91200`, `FullChargeCapacity=73690`, `CycleCount=0`), `55` recent usage entries, and `7` capacity history entries.
- Notable observation in the Windows battery history already visible on this laptop:
  - `2026-11-29` to `2026-12-01`: `FullChargeCapacity = 76608` mWh
  - `2026-12-02`: `FullChargeCapacity = 74929` mWh
  - `2026-12-03`: `FullChargeCapacity = 73690` mWh
- **Suitability**: Great for a one-off session-start import to capture recent capacity history.

---

## 3. Conclusions & Recommendations

1. **Administrator Rights**: **Not required.** All live and static battery telemetry needed by BatteryWatch works under a standard user account. Therefore, the default non-elevated startup method in `BatteryWatch_SPEC.md` section 8.1 (`HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run`) can be used without UAC prompts or Task Scheduler elevation.
2. **Primary Live Polling Strategy (1-second cadence)**:
   - Call `GetSystemPowerStatus` (< 0.01 ms) for Windows' displayed `BatteryLifePercent`, `ACLineStatus`, `BatteryFlag`, and `BatteryLifeTime`.
   - Call `Battery Device IOCTL` (`IOCTL_BATTERY_QUERY_STATUS` + periodic/cached `IOCTL_BATTERY_QUERY_INFORMATION`) (< 0.1 ms) directly via `ctypes` for live `RemainingCapacity` (mWh), `FullChargedCapacity` (mWh), `DesignedCapacity` (mWh), `Voltage` (mV), and signed `Rate` (mW), with `wmi_age_ms = 0` because every 1-second sample is a fresh hardware/driver read.
   - Keep a **WMI `root\WMI` reader** (`BatteryStatus`, `BatteryFullChargedCapacity`) available as a cross-check / fallback if an IOCTL battery handle ever becomes unavailable or changes tag.
   - Import `powercfg /batteryreport /xml` once at session start (in background) for historical full-charge capacity context.
3. **Unavailable / Unreliable Fields on This Hardware**:
   - `CycleCount`: Hardware/firmware reports `0` (not tracked by this Dell/LGC SMBus firmware; must be documented as unavailable/unreported or `0` with caveat, never presented as true wear count).
   - `ManufactureDate`: Not exposed (`None`).
   - `BatteryTemperature`: Not exposed (`None`).
   - `Current (mA)`: Not directly reported by Windows IOCTL/WMI; must be stored only in `current_ma_derived` (`rate_mw / voltage_mv * 1000`) when both `rate_mw` and `voltage_mv > 0` are present.
   - `EstimatedRunTime`: Sentinel `4294967295` (`GetSystemPowerStatus` / IOCTL) or `71582788` (`Win32_Battery`) when on AC or calculating; must be converted to `NULL` whenever it equals the sentinel.
