"""Hardware fixtures exercise the launcher without root access or package changes."""
import os
import shutil
import time
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'A GitHub download (copy)'
        self.root.mkdir()

    def put(self, name, text=''):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def plan(self, family, cpu, present='', missing_driver=False):
        self.put('cpuinfo', cpu)
        script = """
            source ./start.sh
            sys=$1
            cpuinfo=$sys/cpuinfo
            kernel=6.8-test
            family=$2
            present=$3
            available=$4
            modprobe() { echo "$2"; }
            modinfo() { [[ $available == yes ]]; }
            apt-cache() { [[ $2 == linux-modules-extra-6.8-test ]]; }
            installed() { [[ " $present " == *" $1 "* ]]; }
            detect_hardware
            plan_packages
            printf '%s\\n' "$manager" "${drivers[*]}" "${missing[*]}"
        """
        result = subprocess.check_output(
            ['bash','-c',script,'test',str(self.root),family,present,
             'no' if missing_driver else 'yes'],cwd=ROOT,text=True)
        return result.splitlines()

    def test_ubuntu_dell(self):
        self.put('class/dmi/id/modalias','dell_smm_hwmon')
        self.put('bus/wmi/devices/abc/modalias','dell-wmi-ddv')
        self.put('bus/pci/devices/card/class','0x030000')
        self.put('bus/pci/devices/card/modalias','i915')
        self.put('class/nvme/nvme0/model','Example SSD')
        manager,drivers,packages = self.plan('ubuntu debian','GenuineIntel','python3',True)
        self.assertEqual(manager,'apt-get')
        self.assertEqual(drivers,'coretemp dell_smm_hwmon dell_wmi_ddv')
        self.assertEqual(packages.split(),['python3-gi','gir1.2-gtk-4.0','python3-cairo',
                                          'pciutils','udisks2','nvme-cli','linux-modules-extra-6.8-test'])

    def test_fedora_amd(self):
        self.put('bus/acpi/devices/abc/modalias','thinkpad_acpi')
        self.put('bus/pci/devices/gpu/modalias','amdgpu')
        self.put('bus/pci/devices/gpu/class','0x030200')
        self.assertEqual(self.plan('fedora','AuthenticAMD'),
                         ['dnf','k10temp thinkpad_acpi','python3 python3-gobject gtk4 python3-cairo pciutils'])

    def test_arch_arm_no_pci_or_nvme(self):
        self.assertEqual(self.plan('arch','ARMv8','python gtk4'),
                         ['pacman','','python-gobject python-cairo'])

    def test_unsupported_distribution(self):
        self.assertEqual(self.plan('other','ARMv8'),['none','',''])

    def test_debian_already_installed(self):
        self.assertEqual(self.plan('debian','GenuineIntel','python3 python3-gi gir1.2-gtk-4.0 python3-cairo'),
                         ['apt-get','coretemp',''])

    def test_launcher_copy(self):
        desktop = self.root/'Desktop'
        desktop.mkdir()
        self.put('config/user-dirs.dirs',f'XDG_DESKTOP_DIR="{desktop}"')
        env = dict(os.environ, XDG_DATA_HOME=str(self.root), XDG_CONFIG_HOME=str(self.root/'config'))
        subprocess.run(['sh','install.sh'], cwd=ROOT,env=env,check=True)
        app = self.root/'io.local.LinuxHardwareMonitor'
        for file in ['start.sh','install.sh','monitor.py','telemetry.py','style.css','monitor.svg']:
            self.assertEqual((app/file).read_bytes(),(ROOT/file).read_bytes())
        for entry in [ROOT/'Start Linux Hardware Monitor.desktop',
                      self.root/'applications/io.local.LinuxHardwareMonitor.desktop']:
            self.assertNotIn(str(ROOT),entry.read_text())
            self.assertIn('Icon=io.local.LinuxHardwareMonitor\n',entry.read_text())
            self.assertIn('StartupWMClass=io.local.LinuxHardwareMonitor\n',entry.read_text())
        icon = self.root/'icons/hicolor/scalable/apps/io.local.LinuxHardwareMonitor.svg'
        self.assertEqual(icon.read_bytes(),(ROOT/'monitor.svg').read_bytes())

    @unittest.skipUnless(Path('/usr/bin/gio').exists() and shutil.which('xdg-user-dir'),
                         'requires Linux desktop utilities')
    def test_run_as_program(self):
        desktop = self.root/'Desktop'
        desktop.mkdir()
        self.put('config/user-dirs.dirs',f'XDG_DESKTOP_DIR="{desktop}"')
        env = dict(os.environ, HOME=str(self.root), XDG_DATA_HOME=str(self.root/'data'),
                   XDG_CONFIG_HOME=str(self.root/'config'))
        subprocess.run(['sh','install.sh'], cwd=ROOT, env=env, check=True)
        name = 'Start Linux Hardware Monitor.desktop'
        shutil.copy(ROOT/name, self.root/name)
        for launcher, folder in [(self.root/name, self.root),
                                 (desktop/name, self.root/'data/io.local.LinuxHardwareMonitor')]:
            with self.subTest(launcher=launcher):
                marker = folder/'started'
                (folder/'start.sh').write_text('touch "$(dirname "$0")/started"\n')
                subprocess.run([launcher], cwd=desktop, env=env, check=True, timeout=5)
                for _ in range(50):
                    if marker.exists():
                        break
                    time.sleep(0.05)
                self.assertTrue(marker.exists())
