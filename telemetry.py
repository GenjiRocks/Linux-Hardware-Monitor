"""Read Linux counters and sensors without changing any device settings."""
from pathlib import Path
import re
import subprocess
import time
import shutil
import platform

SYS = Path('/sys/class')
DMI = SYS/'dmi/id'
GIB = 1024**3


def read(path, default=''):
    try:
        return Path(path).read_text(errors='replace').strip()
    except OSError:
        return default


def number(path):
    try:
        return int(read(path))
    except ValueError:
        return None


def cpu_times():
    result = {}
    for line in read('/proc/stat').splitlines():
        if line.startswith('cpu'):
            name, *fields = line.split()
            values = list(map(int, fields[:8]))
            result[name] = sum(values), sum(values[3:5])
    return result


def gpu_name(card):
    if shutil.which('lspci') and re.fullmatch(r'[0-9a-f]+:[0-9a-f]+:[0-9a-f]+[.][0-7]',(card/'device').resolve().name):
        try:
            name = subprocess.check_output(['lspci', '-s', (card/'device').resolve().name],
                                           text=True, timeout=2).split(': ', 1)[-1]
            return name.strip().split(' (rev')[0].replace('Corporation ', '')
        except (OSError, subprocess.SubprocessError):
            pass
    return (card/'device/driver').resolve().name if (card/'device/driver').exists() else card.name


def health(full, design):
    if full is not None and design:
        return 100 * full / design


def smart_rows(data):
    fields = [('percentage_used','Endurance used','%'), ('available_spare','Available spare','%'),
              ('critical_warning','Critical warning flags',''), ('power_on_hours','Power on','h'),
              ('power_cycles','Power cycles',''), ('unsafe_shutdowns','Unsafe shutdowns',''),
              ('media_errors','Media errors',''), ('num_err_log_entries','Error log entries',''),
              ('data_units_read','Host reads','TB'), ('data_units_written','Host writes','TB')]
    for key, label, unit in fields:
        try:
            value = int(data[key])
        except (KeyError, ValueError, TypeError):
            continue
        if key == 'percentage_used':
            yield 'Estimated life remaining', max(0, 100-value), '%'
        yield label, value*512000/1e12 if unit == 'TB' else value, unit


class Monitor:
    def __init__(self):
        self.model = read(DMI/'product_name') or platform.node()
        self.cpu = next((s.split(':')[-1].strip() for s in read('/proc/cpuinfo').splitlines()
                         if s.startswith('model name')), platform.machine())
        self.gpus = {p:gpu_name(p) for p in sorted((SYS/'drm').glob('card*'))
                     if re.fullmatch('card[0-9]+',p.name)}
        self.drives = sorted(p for p in (SYS/'block').glob('*')
                             if (p/'device').exists() and not p.name.startswith('sr'))
        self.nvme = sorted(p.name for p in (SYS/'nvme').glob('nvme*')
                           if re.fullmatch('nvme[0-9]+', p.name))
        self.previous = cpu_times()
        self.counters = {}
        self.cached = {}
        self.refresh = 0
        self.last = time.monotonic()

    def sample(self):
        now = time.monotonic()
        elapsed = max(.001, now-self.last)
        self.last = now
        rows = {}

        def add(section, group, label, value, unit=''):
            if value is not None and value != '':
                rows[section,group,label] = (value, unit)

        def delta(key, value):
            old = self.counters.get(key)
            self.counters[key] = value
            if old is not None and value >= old:
                return (value-old)/elapsed

        current = cpu_times()
        for key,(total,idle) in current.items():
            prev,rest = self.previous.get(key, (total,idle))
            label = 'Total' if key == 'cpu' else 'CPU '+key[3:]
            if total > prev:
                add('CPU','Utilization',label, max(0,100*(1-(idle-rest)/(total-prev))), '%')
            if key != 'cpu':
                freq = number(f'/sys/devices/system/cpu/{key}/cpufreq/scaling_cur_freq')
                if freq is not None:
                    add('CPU','Clock speed',label,freq/1000,'MHz')
        self.previous = current
        mem = {}
        for line in read('/proc/meminfo').splitlines():
            key, val, *_ = line.split()
            mem[key[:-1]] = int(val)/1024**2
        if mem.get('MemTotal') and 'MemAvailable' in mem:
            used = mem['MemTotal']-mem['MemAvailable']
            add('Memory','RAM','Utilization',100*used/mem['MemTotal'],'%')
            add('Memory','RAM','Used',used,'GiB')
            for key,label in [('MemTotal','Installed usable'),('MemAvailable','Available'),
                              ('Cached','Cached'),('Buffers','Buffers'),('Dirty','Dirty')]:
                add('Memory','RAM',label,mem.get(key),'GiB')
            add('Memory','Swap','Used',mem['SwapTotal']-mem['SwapFree'],'GiB')
            add('Memory','Swap','Total',mem['SwapTotal'],'GiB')

        for card,name in self.gpus.items():
            group = card.name+'   ·   '+name
            for path,label,unit in [('gt_act_freq_mhz','Actual clock','MHz'),
                                    ('gt_cur_freq_mhz','Requested clock','MHz'),
                                    ('gt_max_freq_mhz','Maximum clock','MHz'),
                                    ('device/gpu_busy_percent','GPU load','%'),
                                    ('gt/gt0/throttle_reason_status','Throttle flag','')]:
                add('Graphics',group,label,number(card/path),unit)
            for key in ['used','total']:
                vram = number(card/('device/mem_info_vram_'+key))
                if vram is not None:
                    add('Graphics',group,'VRAM '+key,vram/GIB,'GiB')
            rc6 = number(card/'gt/gt0/rc6_residency_ms')
            if rc6 is not None:
                rate = delta(card,rc6)
                if rate is not None:
                    add('Graphics',group,'Time outside RC6 sleep',max(0,min(100,100-rate/10)),'%')

        if now >= self.refresh:
            self.cached = {}
            for dev in self.nvme:
                self.cached.update(cached_smart(dev))
            self.refresh = now+60
        rows.update(self.cached)
        disk = shutil.disk_usage('/')
        for label,val in [('Used',disk.used),('Available',disk.free),('Total',disk.total)]:
            add('Storage','Root filesystem',label,val/GIB,'GiB')
        for drive in self.drives:
            group = drive.name+'   ·   '+read(drive/'device/model')
            size = number(drive/'size')
            if size:
                add('Storage',group,'Capacity',size*512/GIB,'GiB')
            stats = read(drive/'stat').split()
            if len(stats)>=10:
                for index,label in [(2,'Read'),(6,'Write'),(9,'Busy')]:
                    rate = delta((drive,index),int(stats[index]))
                    if rate is not None:
                        add('Storage',group,label,min(100,rate/10) if index==9 else rate/2048,
                            '%' if index==9 else 'MiB/s')

        for bat in sorted((SYS/'power_supply').glob('*')):
            if read(bat/'type')!='Battery' or read(bat/'scope')=='Device':
                continue
            group = bat.name+'   ·   '+read(bat/'model_name')
            def get(key):
                return number(bat/key)
            add('Battery',group,'Charge',get('capacity'),'%')
            add('Battery',group,'Status',read(bat/'status'))
            for kind,unit in [('energy','Wh'),('charge','Ah')]:
                full,design = get(kind+'_full'),get(kind+'_full_design')
                if full is not None:
                    add('Battery',group,'Health',health(full,design),'%')
                    for label,value in [('Full capacity',full),('Design capacity',design),
                                        ('Remaining',get(kind+'_now'))]:
                        if value is not None:
                            add('Battery',group,label,value/1e6,unit)
                    if design:
                        break
            add('Battery',group,'Cycles',get('cycle_count'))
            volt,current_a,power = get('voltage_now'),get('current_now'),get('power_now')
            if power is None and volt and current_a is not None:
                power = volt*current_a/1e6
            for label,value,unit in [('Voltage',volt,'V'),('Current',current_a,'A'),('Power',power,'W')]:
                if value is not None:
                    add('Battery',group,label,value/1e6,unit)
            add('Battery',group,'Chemistry',read(bat/'technology'))

        units = {'temp':(1000,'°C'),'fan':(1,'RPM'),'in':(1000,'V'),'curr':(1000,'A'),
                 'power':(1e6,'W'),'energy':(1e6,'J'),'freq':(1e6,'MHz'),'humidity':(1000,'%')}
        for chip in sorted((SYS/'hwmon').glob('*')):
            name = read(chip/'name')
            section = {
                'coretemp':'CPU', 'k10temp':'CPU', 'k8temp':'CPU', 'zenpower':'CPU',
                'cpu_thermal':'CPU', 'cpu_thermal_zone':'CPU', 'nvme':'Storage',
                'drivetemp':'Storage', 'amdgpu':'Graphics', 'i915':'Graphics',
                'xe':'Graphics', 'nouveau':'Graphics', 'nvidia':'Graphics'
            }.get(name,'Sensors')
            if name.startswith('BAT'):
                section = 'Battery'
            group = name+'   ·   '+chip.name
            for path in sorted(chip.glob('*')):
                match = re.fullmatch(r'([a-z]+)(\d+)_(input|average|crit|alarm)',path.name)
                if not match or match[1] not in units:
                    continue
                val = number(path)
                if val is None:
                    continue
                prefix = match[1]+match[2]
                label = read(chip/(prefix+'_label')) or prefix
                if match[3]!='input':
                    label += ' · '+match[3]
                scale,unit = units[match[1]] if match[3]!='alarm' else (1,'')
                if (section,group,label) in rows:
                    label += ' ('+prefix+')'
                add(section,group,label,val/scale,unit)
        for zone in sorted((SYS/'thermal').glob('thermal_zone*')):
            temp = number(zone/'temp')
            if temp is not None:
                add('Sensors','Thermal zones',read(zone/'type')+' · '+zone.name[12:],temp/1000,'°C')
        return rows


def cached_smart(controller):
    """Use the desktop's cached NVMe SMART log, without requesting privileges."""
    from gi.repository import Gio, GLib
    service = 'org.freedesktop.UDisks2'
    root = '/org/freedesktop/UDisks2'
    iface = service+'.NVMe.Controller'


    def call(path,interface,method,args):
        return bus.call_sync(service,path,interface,method,args,None,
                             Gio.DBusCallFlags.NO_AUTO_START,2500,None).unpack()[0]

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM,None)
        namespace = next((SYS/'nvme'/controller).glob(controller+'n[0-9]*'))
        drive = call(root+'/block_devices/'+namespace.name,'org.freedesktop.DBus.Properties',
                     'Get',GLib.Variant('(ss)',(service+'.Block','Drive')))
        properties = call(drive,'org.freedesktop.DBus.Properties','GetAll',GLib.Variant('(s)',(iface,)))
        raw = call(drive,iface,'SmartGetAttributes',GLib.Variant('(a{sv})',({},)))
        if 'percent_used' not in raw:
            return {}
        raw['percentage_used'] = raw['percent_used']
        raw['available_spare'] = raw.get('avail_spare')
        raw['power_on_hours'] = properties.get('SmartPowerOnHours')
        stamp = time.strftime('%Y-%m-%d %H:%M',time.localtime(properties['SmartUpdated']))
        group = 'NVMe SMART · '+controller+'   /   '+stamp
        rows = {('Storage',group,label):(val,unit) for label,val,unit in smart_rows(raw)}
        for key,label in [('total_data_read','Host reads'),('total_data_written','Host writes')]:
            if key in raw:
                rows['Storage',group,label] = raw[key]/1e12,'TB'
        rows['Storage',group,'Critical warnings'] = ', '.join(properties['SmartCriticalWarning']) or 'None',''
        return rows
    except (GLib.Error,StopIteration,KeyError,OSError,TypeError,ValueError):
        return {}


# ACPI platform profiles are independent of per-fan controls.
PROFILE = Path('/sys/firmware/acpi/platform_profile')
PROFILE_NAMES = ('cool', 'quiet', 'low-power', 'balanced', 'balanced-performance', 'performance')


def thermal_profiles():
    current = read(PROFILE)
    offered = read(PROFILE.with_name('platform_profile_choices')).split()
    return current, tuple(name for name in PROFILE_NAMES if name in offered)


def apply_thermal_profile(name):
    current, choices = thermal_profiles()
    if not current or name not in choices:
        raise ValueError('This profile is no longer available.')
    if name == current:
        return
    try:
        PROFILE.write_text(name+'\n')
    except PermissionError:
        if not Path('/usr/bin/pkexec').is_file():
            raise PermissionError('Administrator access is required. Install pkexec or use system settings.')
        result = subprocess.run(['/usr/bin/pkexec', '/usr/bin/tee', str(PROFILE)],
                                input=name+'\n', text=True, capture_output=True, timeout=90)
        if result.returncode:
            raise PermissionError('Profile change cancelled or denied by the system.')
    if read(PROFILE) != name:
        raise OSError('The system did not retain the requested profile. Check your power settings.')


def fan_controls():
    """Only the readable per-fan Dell SMM interface defines 1 as a max request.
    The write-only global switch has different semantics and must be skipped.
    """
    controls = {}
    for chip in sorted((SYS/'hwmon').glob('hwmon[0-9]*')):
        if read(chip/'name') != 'dell_smm':
            continue
        for path in sorted(chip.glob('pwm[1-4]_enable')):
            try:
                if path.stat().st_mode & 0o600 != 0o600:
                    continue
                target = path.resolve(strict=True)
            except OSError:
                continue
            mode = number(target)
            if mode not in (1, 2):
                continue
            index = path.name[3]
            title = read(chip/f'fan{index}_label') or 'Fan'
            controls[target] = (f'{title} · {chip.name} / fan{index}', mode)
    return controls


def set_fan_mode(target, maximum):
    controls = fan_controls()
    if target not in controls:
        raise ValueError('Fan control is no longer available.')
    mode = 1 if maximum else 2
    if mode == 2 and controls[target][1] == 2:
        return
    try:
        target.write_text(f'{mode}\n')
    except PermissionError:
        if not Path('/usr/bin/pkexec').is_file():
            raise PermissionError('Fan control requires administrator access through pkexec.')
        result = subprocess.run(['/usr/bin/pkexec','/usr/bin/tee',str(target)],
                                input=f'{mode}\n',text=True,capture_output=True,timeout=90)
        if result.returncode:
            raise PermissionError('Fan change cancelled or denied. Check the current mode.')
    if fan_controls().get(target,(None,None))[1] != mode:
        raise OSError('Could not verify the requested fan mode. Check the fan speed and restore Auto.')
