import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from telemetry import health, smart_rows
from monitor import Stats,Dashboard,Gtk,Gio


class MonitorTests(unittest.TestCase):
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
