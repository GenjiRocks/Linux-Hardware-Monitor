import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from telemetry import fan_controls, set_fan_mode, health, smart_rows, thermal_profiles, apply_thermal_profile
from monitor import Stats,Dashboard,Gtk,Gio


class MonitorTests(unittest.TestCase):
    def test_max_fan_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp, patch('telemetry.SYS',Path(tmp)):
            chip = Path(tmp)/'hwmon/hwmon5'
            chip.mkdir(parents=True)
            (chip/'name').write_text('dell_smm')
            target = chip/'pwm1_enable'
            target.write_text('2')
            target.chmod(0o644)
            self.assertEqual(fan_controls()[target][1],2)
            set_fan_mode(target,True)
            self.assertEqual(target.read_text(),'1\n')
            set_fan_mode(target,False)
            self.assertEqual(target.read_text(),'2\n')
            target.chmod(0o200)
            self.assertFalse(fan_controls())
            target.chmod(0o644)
            (chip/'name').write_text('other')
            with self.assertRaises(ValueError):
                set_fan_mode(target,True)
            self.assertEqual(target.read_text(),'2\n')

    def test_thermal_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)/'platform_profile'
            with patch('telemetry.PROFILE',profile):
                self.assertEqual(thermal_profiles(),('',()))
                profile.write_text('balanced')
                profile.with_name('platform_profile_choices').write_text('quiet balanced unknown')
                self.assertEqual(thermal_profiles(),('balanced',('quiet','balanced')))
                for bad in ['performance','unknown','quiet\nbalanced']:
                    with self.assertRaises(ValueError):
                        apply_thermal_profile(bad)
                self.assertEqual(profile.read_text(),'balanced')
                apply_thermal_profile('quiet')
                self.assertEqual(profile.read_text(),'quiet\n')

    def test_cancelled_profile(self):
        with patch('telemetry.thermal_profiles',return_value=('balanced',('quiet','balanced'))), \
             patch('telemetry.PROFILE') as profile, patch('telemetry.subprocess.run') as run, \
             patch.object(Path,'is_file',return_value=True):
            profile.write_text.side_effect = PermissionError()
            run.return_value.returncode = 126
            with self.assertRaises(PermissionError):
                apply_thermal_profile('quiet')
            self.assertEqual(run.call_args.kwargs['input'],'quiet\n')

    def test_battery(self):
        self.assertAlmostEqual(health(2747,3685),74.545,places=2)
        self.assertIsNone(health(1000,0))
        self.assertIsNone(health(None,1000))

    def test_endurance(self):
        self.assertIn(('Estimated life remaining',85,'%'), list(smart_rows({'percentage_used':15})))
        self.assertIn(('Estimated life remaining',0,'%'), list(smart_rows({'percentage_used':103})))
        self.assertEqual(list(smart_rows({})),[])
        self.assertIn(('Host writes',.512,'TB'), list(smart_rows({'data_units_written':1000000})))

    def test_stats(self):
        stat = Stats()
        for value in [0,30,15]:
            stat.update(value,'°C')
        self.assertEqual(stat.fields(),['15.0 °C','0.0 °C','30.0 °C','15.0 °C'])

    def test_export(self):
        win = Mock()
        key = ('CPU','Utilization','Total')
        win.layout = [key]
        stat = Stats()
        stat.update(50,'%')
        win.stats = {key:stat}
        with tempfile.TemporaryDirectory() as tmp,patch.object(Gtk.FileChooserNative,'new') as chooser:
            path = Path(tmp)/'out.csv'
            dialog = chooser.return_value
            dialog.get_file.return_value = Gio.File.new_for_path(str(path))
            Dashboard.export(win)
            dialog.connect.call_args.args[1](dialog,Gtk.ResponseType.ACCEPT)
            with path.open() as stream:
                report = list(csv.reader(stream))
            self.assertEqual(report[1],[*key,*stat.fields()])


if __name__=='__main__':
    unittest.main()
