# Linux Hardware Monitor

Monitor CPU, graphics, memory, drives, battery health, and hardware sensors in one Linux desktop app. Follow live charts, compare current readings with session minimums, maximums, and averages, or export a CSV report.

![Linux Hardware Monitor dashboard with live CPU, GPU, memory, SSD, battery and fan readings](docs/screenshots/overview.png)

## Quick start

1. On GitHub, click **Code → Download ZIP**.
2. Extract the entire ZIP and open the extracted folder.
3. Double-click **Start Linux Hardware Monitor.desktop**. If your desktop asks, review the launcher and choose **Allow Launching**.
4. Approve any package installation or sensor driver requests you want to allow. The app opens when setup finishes if the required libraries are available.

**If double-clicking opens a text editor or does nothing**, open a terminal in the extracted folder and run

```bash
bash start.sh
```

Run the launcher as your regular user. It requests administrator access only for individual setup operations. You don't need to run the app with `sudo`.

**Next time**, search for **Linux Hardware Monitor** in your Applications menu. Setup also creates a shortcut if your desktop folder is configured. Once the installed copy opens, you can delete the extracted download.

## What you can monitor

| Component | Available readings |
| --- | --- |
| CPU | Overall and per-thread utilization, clock speeds, core and package temperatures |
| Graphics | GPU clocks, load, video memory, temperatures, or Intel RC6 sleep activity |
| Memory | RAM usage, available memory, cache, buffers, and swap |
| Storage | Free space on the root filesystem, drive activity, temperatures, and NVMe SMART health |
| Battery | Charge, capacity, estimated health, cycle count, voltage, current, and power |
| Other sensors | Fan speeds, thermal zones, voltages, and manufacturer-specific readings |

Available readings depend on the hardware, kernel, drivers, and permissions. A dash means no reading is available. Zero is a measured value.

## Using the dashboard

- Click a card to see the component's readings, or open **All sensors** to browse everything.
- Click a section header to collapse or expand it. Hidden readings keep updating. The app remembers your choices until you close it.
- Search by component, group, or sensor. Matching sections open automatically. Clear the search to restore your layout.
- **Pause** freezes the display. **Reset** starts fresh statistics from the displayed sample.
- **Export CSV** saves every reading matching the current page and filter, including collapsed sections.

Live readings refresh every two seconds. Charts show up to 45 samples each and use independent scales.

### Fan Control (Beta)

Open **Fan Control** to see fan speeds and temperatures together. If Linux exposes [platform profiles](https://docs.kernel.org/userspace-api/sysfs-platform_profile.html), choose a supported profile and click **Apply profile**. The active profile appears above the selector. You may be asked to authenticate.

The profile applies system-wide and can affect noise, performance, and battery life. In automatic mode, firmware manages fan speed. Your desktop power manager may override the selection. To switch back, select the previous profile and apply it again.

**Max Fan (Beta)** requests the highest speed for one selected fan. Choose **Restore Auto** before closing the app to return control to firmware. Manual mode can outlast the app. The mode indicator shows what the driver reports. Check the live RPM reading to see the actual speed.

This feature supports the readable per-fan interface of the [Dell SMM kernel driver](https://docs.kernel.org/hwmon/dell-smm-hwmon.html#enabling-disabling-automatic-bios-fan-control). It stays disabled on systems with RPM monitoring alone, write-only global switches, or unsupported drivers. A thermal profile does not guarantee maximum RPM. Custom fan curves and exact RPM targets are unavailable.

### Understanding health readings

**Battery health** compares the battery's current full capacity with its original design capacity. A battery can be fully charged and still show less than 100% health.

**Estimated SSD life** uses the NVMe drive's reported percentage of rated endurance used. For example, 15% used gives an estimated 85% remaining. This does not predict a failure date. SATA drive endurance is currently unsupported.

The app checks the system's cached SMART report once per minute. The section header shows the snapshot time. If no cached report is available, **Storage → Read SMART** can request administrator access for a one-time, read-only check.

![Storage view showing NVMe SMART endurance, media errors, disk usage and temperatures](docs/screenshots/storage.png)

## Compatibility and setup

| Distribution | Package manager | Testing |
| --- | --- | --- |
| Ubuntu | APT | Live launch and sensor detection on Ubuntu 26.04, simulated missing packages |
| Debian | APT | Simulated package selection |
| Fedora | DNF | Simulated package selection |
| Arch Linux | pacman | Simulated package selection |
| Manjaro | pacman | Uses the Arch setup path, unverified on Manjaro |
| Other Linux distributions | Manual installation | Simulated fallback |

To see what the launcher detects **without installing anything**, run this from the extracted folder.

```bash
bash start.sh --check
```

Setup checks the CPU vendor and device IDs against the running kernel. It can load selected sensor modules, including Intel `coretemp`, AMD `k10temp`, and supported manufacturer-specific modules. It skips loaded modules and respects kernel module blacklists. On Ubuntu and Fedora it can request matching kernel module packages when available.

The launcher leaves graphics and storage driver selection to Linux. It does not replace the kernel, install proprietary graphics drivers, change firmware, or control fan speeds.

### Manual setup

Automatic package installation needs a writable system, configured repositories, and a working polkit authentication agent with `pkexec`. Downloads require internet access. On other distributions or immutable systems, use your distribution's package manager to install the following dependencies.

- **Required** — Bash, system Python 3, GTK 4, PyGObject, and Pycairo
- **PCI graphics names** — `pciutils`
- **NVMe health** — `udisks2` for cached reports and `nvme-cli` for manual checks

To run directly from the extracted folder without installing shortcuts or loading modules, use

```bash
/usr/bin/python3 monitor.py
```

## Troubleshooting

| Problem | What to try |
| --- | --- |
| The launcher won't open | Run `bash start.sh` in the extracted folder to see any errors. |
| Package installation fails | Check your network and repositories, then run `bash start.sh --check` to review missing packages on supported distributions. |
| A fan or temperature reading is missing | Check **All sensors** and clear the search. Some firmware and kernel drivers expose only a subset of readings. |
| Intel graphics shows 0 MHz | The GPU may be asleep. Time outside RC6 includes idle time and does not measure GPU utilization. |

## Update or uninstall

**Update** by closing the app, extracting the latest ZIP, and running the new launcher.

**Uninstall** by closing the app and moving the following items to Trash. The paths are relative to `~/.local/share/`, or to `$XDG_DATA_HOME` if you set it.

- `io.local.LinuxHardwareMonitor/`
- `applications/io.local.LinuxHardwareMonitor.desktop`
- `icons/hicolor/scalable/apps/io.local.LinuxHardwareMonitor.svg`

Remove **Start Linux Hardware Monitor.desktop** from your desktop if present. This leaves shared system packages and exported reports in place.

## Development

Run the calculation, CSV export, hardware detection, and installation tests from the project root.

```bash
/usr/bin/python3 -m unittest -v
```

When reporting an issue, include your distribution, kernel version, the affected component, and the output of `bash start.sh --check`. Review logs for personal information before posting.
# Linux-Hardware-Monitor
