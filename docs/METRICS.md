# BatteryWatch Metrics Specification (Dell XPS 15 7590)

This document classifies every battery metric on the target Dell XPS 15 7590 (`Windows 10 10.0.19045`) based on the **Phase 0 hardware probe** (`docs/HARDWARE_PROBE_REPORT.md`), not assumptions.

## Metric Classification Rules
- **Reported**: Returned directly by Windows APIs or the ACPI battery driver.
- **Derived**: Calculated by BatteryWatch strictly from reported values (`NULL` if any input is `NULL`).
- **Estimated**: Produced by Windows as an estimate.
- **Unavailable**: Not exposed by this hardware/driver, or reported as a non-functional sentinel/constant. Stored as `NULL` and displayed as `"Not available"`.

---

## 1. Live Telemetry Metrics (1-Second Polling)

| Metric | Kind | Source on XPS 15 7590 | Probe Observation & Caveats |
| --- | --- | --- | --- |
| `percent` | **Reported** (coarse display) | `GetSystemPowerStatus.BatteryLifePercent` | Integer `0–100` (`255` -> `NULL`). Coarse, potentially delayed OS display percentage; never treated as exact stored energy. Observed lagging/differing by 1 point vs `Win32_Battery` (`35` vs `34`). |
| `ac_online` | **Reported** | `GetSystemPowerStatus.ACLineStatus` (cross-checked with IOCTL `PowerState & 0x1`) | `1` = online, `0` = offline, `255` -> `NULL`. |
| `charging` | **Reported** | IOCTL `PowerState & 0x4` / `BatteryFlag & 0x8` | Boolean (`0`/`1`). |
| `discharging` | **Reported** | IOCTL `PowerState & 0x2` / WMI `BatteryStatus.Discharging` | Boolean (`0`/`1`). |
| `remaining_mwh` | **Reported** | `IOCTL_BATTERY_QUERY_STATUS.Capacity` (cross-checked with `root\WMI:BatteryStatus.RemainingCapacity`) | Live mWh (`25639` mWh observed). `0xFFFFFFFF` -> `NULL`. |
| `full_charge_mwh` | **Reported** | `IOCTL_BATTERY_QUERY_INFORMATION.FullChargedCapacity` (and `root\WMI:BatteryFullChargedCapacity`) | Live/firmware mWh (`73690` mWh observed; `powercfg` history shows it shifted from `76608` -> `74929` -> `73690` over recent days). |
| `design_mwh` | **Reported** | `IOCTL_BATTERY_QUERY_INFORMATION.DesignedCapacity` (and `powercfg`) | `91200` mWh on `DELL 5XJ28`. Note: `root\WMI:BatteryStaticData` fails with `Generic failure` on this machine, so IOCTL is required. |
| `derived_percent` | **Derived** | `(remaining_mwh / full_charge_mwh) * 100.0` | Computed only when both `remaining_mwh` and `full_charge_mwh > 0` are present; otherwise `NULL`. Enables comparing OS displayed `%` against raw energy ratio. |
| `voltage_mv` | **Reported** | `IOCTL_BATTERY_QUERY_STATUS.Voltage` (cross-checked with `root\WMI:BatteryStatus.Voltage`) | Live millivolts (`12327` mV observed). `0xFFFFFFFF` -> `NULL`. |
| `rate_mw` | **Reported** | `IOCTL_BATTERY_QUERY_STATUS.Rate` (signed mW) | Positive when charging (`+32558` mW observed), negative when discharging, `0` when idle, `0x80000000` (`-2147483648`) -> `NULL`. |
| `current_ma_derived` | **Derived** | `(rate_mw / voltage_mv) * 1000.0` | Hardware/IOCTL does not report current in mA directly. Stored as `NULL` if `rate_mw` or `voltage_mv` is missing or `voltage_mv <= 0`. |
| `est_runtime_sec` | **Estimated** | `GetSystemPowerStatus.BatteryLifeTime` | Produced by Windows when discharging. Returns `0xFFFFFFFF` (`NULL`) when on AC or calculating (`Win32_Battery.EstimatedRunTime` returns `71582788` sentinel on AC). |

---

## 2. Static & Historical Metrics

| Metric | Kind | Source on XPS 15 7590 | Probe Observation & Caveats |
| --- | --- | --- | --- |
| Battery Health (`%`) | **Derived** | `(full_charge_mwh / design_mwh) * 100.0` | Observed: `73690 / 91200 = 80.80%`. Shown only when both capacities are available. |
| Device / Manufacturer / Serial / Chemistry | **Reported** | `IOCTL_BATTERY_QUERY_INFORMATION` & `powercfg` | `DELL 5XJ28`, `LGC-LGC8.33`, `1210`, `LION`. |
| `cycle_count` | **Unavailable / Unreported by firmware** | IOCTL / `root\WMI:BatteryCycleCount` / `powercfg` | Machine firmware consistently returns `0` across all interfaces. Must be noted as firmware-reported `0` / effectively unavailable for wear tracking. |
| `manufacture_date` | **Unavailable** | IOCTL / `powercfg` | Returns `None` / empty string on this battery. |
| `temperature` | **Unavailable** | IOCTL `BatteryTemperature` | Query fails / not exposed by ACPI battery driver (`None`). |
| `powercfg` Capacity History | **Reported** | `powercfg /batteryreport /xml` | Daily historical `FullChargeCapacity` and `DesignCapacity` imported once at monitoring session start. |

---

## 3. Coverage & Sampling Limits (Section 8.1)

- BatteryWatch monitors **only while the owner is signed in** to Windows.
- Time spent **shut down, asleep, hibernated, or at the Windows sign-in screen before login** is **not covered**.
- Unmonitored intervals are recorded explicitly in `monitoring_gaps` (`sleep`, `hibernate`, `shutdown`, `crash`, `read_failure`, or `unknown`) and are never interpolated or filled with synthetic readings.
- Note on Windows 10 Fast Startup: A normal Windows 10 shutdown with Fast Startup enabled triggers a kernel hibernate transition; BatteryWatch listens for `WM_QUERYENDSESSION`/`WM_ENDSESSION` to flush and close sessions cleanly, and records the resulting gap on next sign-in/wake.
