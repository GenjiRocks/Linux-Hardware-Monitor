#!/bin/bash
# Keep discovery and package planning unprivileged. Never run downloaded code as root.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

message() {
    echo "$1" >&2
    if command -v zenity >/dev/null; then
        zenity --warning --no-markup --title="Linux Hardware Monitor" --text="$1" || true
    elif command -v notify-send >/dev/null; then
        notify-send "Linux Hardware Monitor" "$1" || true
    fi
}

detect_hardware() {
    drivers=()
    nvme=false
    pci=false
    local alias module
    declare -A seen=()
    compgen -G "$sys/class/nvme/nvme[0-9]*" >/dev/null && nvme=true
    for alias in "$sys"/bus/pci/devices/*/class; do
        if [[ -r $alias && $(<"$alias") == 0x03* ]]; then pci=true; break; fi
    done
    if grep -q GenuineIntel "$cpuinfo"; then
        drivers+=(coretemp)
    elif grep -q AuthenticAMD "$cpuinfo"; then
        drivers+=(k10temp)
    fi
    # Resolve hardware IDs through the running kernel's modules.alias database.
    # Only allow sensor modules. Never change disk, graphics or network bindings.
    for alias in "$sys"/class/dmi/id/modalias "$sys"/bus/{wmi,acpi,pci}/devices/*/modalias; do
        [[ -r $alias ]] || continue
        while read -r module; do
            module=${module//-/_}
            case "$module" in
                dell_wmi_ddv|dell_smm_hwmon|thinkpad_acpi|asus_wmi_sensors|asus_ec_sensors|asus_atk0110|hp_wmi_sensors|applesmc|fam15h_power|zenpower|k8temp|k10temp)
                    [[ -z ${seen[$module]:-} && " ${drivers[*]} " != *" $module "* ]] || continue
                    seen[$module]=1
                    drivers+=("$module");;
            esac
        done < <(modprobe --resolve-alias "$(<"$alias")" 2>/dev/null || true)
    done
}

installed() {
    case "$manager" in
        apt-get) [[ $(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null) == installed ]];;
        dnf) rpm -q "$1" >/dev/null 2>&1;;
        pacman) pacman -Q "$1" >/dev/null 2>&1;;
        *) return 1;;
    esac
}

plan_packages() {
    manager=none
    packages=()
    install_cmd=()
    missing=()
    local item module candidate
    case " $family " in
        *" ubuntu "*|*" debian "*)
            manager=apt-get
            packages=(python3 python3-gi gir1.2-gtk-4.0 python3-cairo)
            install_cmd=(/usr/bin/apt-get install -y --no-remove --no-install-recommends);;
        *" fedora "*)
            manager=dnf
            packages=(python3 python3-gobject gtk4 python3-cairo)
            install_cmd=(/usr/bin/dnf install -y);;
        *" arch "*|*" manjaro "*)
            manager=pacman
            packages=(python python-gobject gtk4 python-cairo)
            install_cmd=(/usr/bin/pacman -S --needed --noconfirm);;
        *) return 0;;
    esac
    if "$pci"; then packages+=(pciutils); fi
    if "$nvme"; then packages+=(udisks2 nvme-cli); fi
    for module in "${drivers[@]}"; do
        [[ ! -d $sys/module/$module ]] || continue
        modinfo "$module" >/dev/null 2>&1 && continue
        case " $family " in
            *" ubuntu "*)
                for candidate in "linux-modules-$kernel" "linux-modules-extra-$kernel"; do
                    if apt-cache show "$candidate" >/dev/null 2>&1; then packages+=("$candidate"); fi
                done;;
            *" fedora "*)
                for candidate in "kernel-modules-$kernel" "kernel-modules-extra-$kernel"; do
                    if dnf -q --cacheonly list --available "$candidate" >/dev/null 2>&1; then packages+=("$candidate"); fi
                done;;
        esac
        break
    done
    for item in "${packages[@]}"; do
        if ! installed "$item"; then missing+=("$item"); fi
    done
}

install_packages() {
    (( ${#missing[@]} )) || return 0
    if [[ ! -x ${install_cmd[0]} || ! -x /usr/bin/pkexec ]]; then
        message "Install these packages using your package manager: ${missing[*]}"
        return
    fi
    local result=0
    if command -v zenity >/dev/null; then
        set +e
        pkexec "${install_cmd[@]}" "${missing[@]}" | zenity --progress --pulsate --no-cancel --auto-close \
            --title="Linux Hardware Monitor setup" --text="Installing ${missing[*]} …"
        result=${PIPESTATUS[0]}
        set -e
    else
        pkexec "${install_cmd[@]}" "${missing[@]}" || result=$?
    fi
    if (( result )); then
        message "Installation cancelled or failed. Check your repositories and try again. Requested packages: ${missing[*]}"
    fi
}

main() {
    cd -- "$(dirname -- "$0")"
    sys=/sys
    cpuinfo=/proc/cpuinfo
    kernel=$(uname -r)
    family=$(if [[ -r /etc/os-release ]]; then . /etc/os-release; echo "${ID:-} ${ID_LIKE:-}"; fi)
    detect_hardware
    plan_packages
    if [[ ${1:-} == --check ]]; then
        printf 'System: %s (%s)\nPackage manager: %s\nPCI graphics: %s\nNVMe: %s\nSensor candidates: %s\nMissing packages: %s\n' \
            "$family" "$kernel" "$manager" "$pci" "$nvme" "${drivers[*]:-none}" "${missing[*]:-none}"
        return
    fi
    if (( EUID == 0 )); then
        message 'Start Linux Hardware Monitor from your normal desktop account.'
        exit 1
    fi
    install_packages
    if ! /usr/bin/python3 -c 'import gi,cairo; gi.require_version("Gtk","4.0"); from gi.repository import Gtk'; then
        message 'Install Python 3, GTK 4, PyGObject and Pycairo with your distribution package manager and try again.'
        exit 1
    fi
    local module loader
    loader=$(command -v modprobe || true)
    if [[ -x /usr/bin/pkexec && -x $loader ]]; then
        if (( ${#missing[@]} )); then detect_hardware; fi
        for module in "${drivers[@]}"; do
            [[ ! -d $sys/module/$module ]] || continue
            modinfo "$module" >/dev/null 2>&1 || continue
            pkexec "$loader" --use-blacklist "$module" || break
        done
    fi
    if [[ ! $PWD -ef ${XDG_DATA_HOME:-$HOME/.local/share}/io.local.LinuxHardwareMonitor ]]; then
        /bin/sh ./install.sh || message 'Could not install the shortcuts. Opening from this folder.'
    fi
    exec /usr/bin/python3 "$PWD/monitor.py"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
