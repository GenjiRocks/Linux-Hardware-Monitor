#!/bin/sh
set -eu
cd "$(dirname "$0")"
dest="${XDG_DATA_HOME:-$HOME/.local/share}"
app="$dest/io.local.LinuxHardwareMonitor"
mkdir -p "$dest/applications" "$dest/icons/hicolor/scalable/apps" "$app"
if [ ! "$PWD" -ef "$app" ]; then
    install -m 644 monitor.svg monitor.py telemetry.py style.css "$app/"
    install -m 755 start.sh install.sh "$app/"
fi
install -m 644 monitor.svg "$dest/icons/hicolor/scalable/apps/io.local.LinuxHardwareMonitor.svg"
touch "$dest/icons/hicolor"
entry="$dest/applications/io.local.LinuxHardwareMonitor.desktop"
cat > "$entry" <<'DESKTOP'
#!/usr/bin/gio launch
[Desktop Entry]
Type=Application
Name=Linux Hardware Monitor
Comment=Live CPU, graphics, memory, storage, battery and thermal sensors
Exec=/bin/bash -c "exec /bin/bash \\"\\${XDG_DATA_HOME:-\\$HOME/.local/share}/io.local.LinuxHardwareMonitor/start.sh\\""
Icon=io.local.LinuxHardwareMonitor
StartupWMClass=io.local.LinuxHardwareMonitor
Terminal=false
Categories=System;Monitor;GTK;
Keywords=Linux;CPU;GPU;Sensors;Hardware;Battery;SMART;
DESKTOP
desktop=$(xdg-user-dir DESKTOP 2>/dev/null || true)
if [ -d "$desktop" ] && [ "$desktop" != "$HOME" ]; then
    target="$desktop/Start Linux Hardware Monitor.desktop"
    sed 's/^Name=.*/Name=Start Linux Hardware Monitor/' "$entry" > "$target"
    chmod 755 "$target"
    gio set "$target" metadata::trusted true 2>/dev/null || true
fi
