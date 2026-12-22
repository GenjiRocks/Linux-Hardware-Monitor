#!/usr/bin/python3
import csv
import json
import subprocess
import threading
from collections import deque
from pathlib import Path
import datetime

import gi
gi.require_version('Gtk','4.0')
from gi.repository import Gtk, Gdk, GLib, Pango, Gio
import cairo
from telemetry import thermal_profiles, apply_thermal_profile, fan_controls, set_fan_mode
from telemetry import Monitor, smart_rows, DMI, read, platform, shutil

APP_ID = 'io.local.LinuxHardwareMonitor'
BASE = Path(__file__).resolve().parent
PAGES = {'Overview':'view-grid','CPU':'power-profile-performance','Graphics':'video-display',
         'Memory':'computer','Storage':'drive-harddisk-solidstate','Battery':'battery',
         'Sensors':'view-list','Fan Control':'preferences-system'}
HEADERS = ['Sensor','Current','Minimum','Maximum','Average']


def styled(widget, css):
    if css:
        widget.add_css_class(css)
    return widget


def box(vertical=False, gap=0, css=''):
    return styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                          spacing=gap),css)


def label(text='', css='', expand=False, right=False):
    w = styled(Gtk.Label(label=text, xalign=1 if right else 0, hexpand=expand),css)
    w.set_ellipsize(Pango.EllipsizeMode.END)
    w.set_max_width_chars(1 if expand else 60)
    return w


def button(text, callback, icon=None, css='control'):
    w = styled(Gtk.Button(),css)
    inner = box(gap=10)
    if icon:
        inner.append(Gtk.Image.new_from_icon_name(icon+'-symbolic'))
    w.text = label(text)
    inner.append(w.text)
    w.set_child(inner)
    w.connect('clicked',lambda *_: callback())
    return w


def fmt(value, unit):
    if isinstance(value,str):
        return value
    if value is None:
        return '—'
    digits = 0 if unit in ('MHz','RPM','') else 1 if unit in ('%','°C') else 2
    return f'{value:,.{digits}f} {unit}'.strip()


class Stats:
    def __init__(self):
        self.low = self.high = None
        self.total = self.count = 0
        self.history = deque(maxlen=45)

    def update(self, value, unit):
        self.value,self.unit = value,unit
        if isinstance(value,str):
            return
        self.low = min(self.low,value) if self.count else value
        self.high = max(self.high,value) if self.count else value
        self.total += value
        self.count += 1
        self.history.append(value)

    def fields(self):
        return [fmt(v,self.unit) for v in (self.value,self.low,self.high,
                                           self.total/self.count if self.count else None)]


def chart(values, color, percent):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32,90,40)
    ctx = cairo.Context(surface)
    ctx.scale(.5,.5)
    rgb = tuple(int(color[i:i+2],16)/255 for i in (1,3,5))
    if values:
        top = 100 if percent else max(1,max(values)*1.1)
        bottom = 0 if percent else min(values)*.85
        for i,v in enumerate(values):
            x = 175-(len(values)-1-i)*170/44
            y = 73-65*(v-bottom)/(top-bottom)
            ctx.line_to(x,y)
        ctx.set_source_rgb(*rgb)
        ctx.set_line_width(3.5)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.stroke_preserve()
        ctx.line_to(x,80)
        ctx.line_to(175-(len(values)-1)*170/44,80)
        fill = cairo.LinearGradient(0,0,0,80)
        fill.add_color_stop_rgba(0,*rgb,.4)
        fill.add_color_stop_rgba(1,*rgb,0)
        ctx.set_source(fill)
        ctx.fill()
        ctx.arc(x,y,4,0,6.284)
        ctx.set_source_rgb(*rgb)
        ctx.fill()
    return Gdk.MemoryTexture.new(90,40,Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                  GLib.Bytes.new(bytes(surface.get_data())),360)


class Dashboard(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app,title='Linux Hardware Monitor',default_width=1120,default_height=800)
        self.set_icon_name(APP_ID)
        self.add_css_class('main')
        provider = Gtk.CssProvider()
        provider.load_from_path(str(BASE/'style.css'))
        Gtk.StyleContext.add_provider_for_display(self.get_display(),provider,800)
        self.set_titlebar(Gtk.HeaderBar())
        self.monitor = Monitor()
        self.stats,self.smart,self.nav,self.cards = {},{}, {},[]
        self.page,self.layout,self.paused,self.pending = 'Overview',None,False,False
        self.collapsed = set()
        self.filter_collapsed = set()
        self.last_query = ''
        root = box()
        self.set_child(root)
        sidebar = box(True,5,'sidebar')
        sidebar.set_size_request(182,-1)
        root.append(sidebar)
        brand = box(gap=10)
        brand.set_margin_start(8)
        logo = Gtk.Image.new_from_file(str(BASE/'monitor.svg'))
        logo.set_pixel_size(34)
        brand.append(logo)
        brand.append(label('Linux Hardware\nMonitor','brand'))
        sidebar.append(brand)
        for page,icon in PAGES.items():
            if page in ('Overview','CPU','Sensors'):
                title = label({'Overview':'MONITOR','CPU':'COMPONENTS','Sensors':'DETAILS'}[page],'caption')
                title.set_margin_start(12)
                title.set_margin_top(22)
                title.set_margin_bottom(5)
                sidebar.append(title)
            item = button('All sensors' if page=='Sensors' else page,lambda p=page:self.select(p),icon,'nav')
            if page == 'Fan Control':
                item.get_child().append(label('BETA','beta'))
            self.nav[page] = item
            sidebar.append(item)
        spacer = box()
        spacer.set_vexpand(True)
        sidebar.append(spacer)
        self.live = label('●  Live   ·   2 s','live')
        sidebar.append(self.live)
        sidebar.append(label(self.monitor.model,'cardtitle'))
        sidebar.append(label('BIOS '+read(DMI/'bios_version'),'muted'))
        content = box(True,14,'content')
        content.set_hexpand(True)
        root.append(content)
        top = box(gap=8)
        content.append(top)
        self.title_label = label('','titletext',True)
        top.append(self.title_label)
        self.pause = button('Pause',self.toggle,'media-playback-pause')
        top.append(self.pause)
        top.append(button('Reset',self.reset,'view-refresh'))
        top.append(button('Export CSV',self.export,'document-save'))
        self.subtitle = label('','muted',True)
        content.append(self.subtitle)
        self.grid = Gtk.Grid(column_spacing=12,row_spacing=12,column_homogeneous=True)
        content.append(self.grid)
        for i,(name,page,color) in enumerate([
                ('CPU load','CPU','#60a9ff'),('GPU clock','Graphics','#bb95ff'),
                ('Memory','Memory','#48dac5'),('SSD temperature','Storage','#ffad67'),
                ('Battery','Battery','#7cde91'),('CPU fan','Fan Control','#64d1ff')]):
            card = styled(Gtk.Button(),'card')
            card.connect('clicked',lambda w,p=page:self.select('Memory' if p=='Battery' and not any(
                k[0]=='Battery' and k[2]=='Charge' for k in self.stats) else p))
            inner = box(True,3)
            line = box(gap=3)
            title = label(name,'cardtitle',True)
            line.append(title)
            value = label('—','value',True)
            graph = Gtk.Picture(width_request=76,height_request=34,can_shrink=True)
            inner.append(line)
            line2 = box(gap=3)
            line2.append(value)
            line2.append(graph)
            inner.append(line2)
            sub = label('','muted',True)
            inner.append(sub)
            card.set_child(inner)
            self.grid.attach(card,i%3,i//3,1,1)
            self.cards.append((title,value,sub,graph,color))
        self.fan_panel = box(True,10,'fan-panel')
        content.append(self.fan_panel)
        info = box(gap=10)
        info.append(label('BETA','beta'))
        info.append(label('Thermal profile','section',True))
        self.profile_status = label('','cardtitle')
        info.append(self.profile_status)
        self.fan_panel.append(info)
        self.profile_note = label('','muted',True)
        self.profile_note.set_ellipsize(Pango.EllipsizeMode.NONE)
        self.profile_note.set_wrap(True)
        self.profile_note.set_max_width_chars(90)
        self.fan_panel.append(self.profile_note)
        self.profile_controls = box(gap=10)
        self.profile_choices = Gtk.DropDown.new_from_strings([])
        self.profile_choices.set_hexpand(True)
        self.profile_controls.append(self.profile_choices)
        self.apply_profile = button('Apply profile',self.change_profile)
        self.profile_controls.append(self.apply_profile)
        self.fan_panel.append(self.profile_controls)
        self.profile_result = label('','note',True)
        self.profile_result.set_visible(False)
        self.fan_panel.append(self.profile_result)
        self.fan_controls = {}
        self.fan_busy = False
        self.fan_bar = box(gap=10)
        self.fan_panel.append(self.fan_bar)
        self.fan_select = Gtk.DropDown.new_from_strings([])
        self.fan_select.set_hexpand(True)
        self.fan_select.connect('notify::selected',lambda *_:self.show_fan_mode())
        self.fan_bar.append(self.fan_select)
        self.fan_mode = label('','cardtitle')
        self.fan_bar.append(self.fan_mode)
        self.max_fan = button('Max Fan',lambda:self.change_fan(True))
        self.auto_fan = button('Restore Auto',lambda:self.change_fan(False))
        self.fan_bar.append(self.max_fan)
        self.fan_bar.append(self.auto_fan)
        self.fan_hint = label('','muted',True)
        self.fan_hint.set_wrap(True)
        self.fan_hint.set_ellipsize(Pango.EllipsizeMode.NONE)
        self.fan_hint.set_max_width_chars(90)
        self.fan_panel.append(self.fan_hint)
        self.fan_result = label('','note',True)
        self.fan_result.set_visible(False)
        self.fan_panel.append(self.fan_result)
        self.profile_state = None
        self.changing_profile = False
        self.profile_choices.connect('notify::selected', self.profile_selection)
        self.smartbar = box(gap=10)
        self.smartnote = label('Read NVMe endurance and error counters on demand.','muted',True)
        self.smartnote.set_wrap(True)
        self.smartnote.set_ellipsize(Pango.EllipsizeMode.NONE)
        self.smartnote.set_max_width_chars(60)
        self.smartbar.append(self.smartnote)
        self.smart_buttons = []
        for dev in self.monitor.nvme:
            b = button('Read SMART · '+dev,lambda d=dev:self.check_smart(d))
            self.smart_buttons.append(b)
            self.smartbar.append(b)
        content.append(self.smartbar)
        tools = box(gap=10)
        self.count = label('','section',True)
        tools.append(self.count)
        self.search = Gtk.SearchEntry(placeholder_text='Filter sensors…')
        self.search.connect('search-changed',lambda *_:self.render())
        tools.append(self.search)
        content.append(tools)
        panel = box(True,0,'panel')
        panel.set_overflow(Gtk.Overflow.HIDDEN)
        content.append(panel)
        panel.append(self.line(HEADERS,True)[0])
        self.scroll = Gtk.ScrolledWindow(vexpand=True,min_content_height=115)
        self.scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        panel.append(self.scroll)
        self.notice = label('','note',True)
        self.notice.set_visible(False)
        content.append(self.notice)
        self.select('Overview')
        self.tick()
        GLib.timeout_add_seconds(2,self.tick)

    def select(self,page):
        self.page = page
        for key,item in self.nav.items():
            (item.add_css_class if key==page else item.remove_css_class)('selected')
        self.title_label.set_text('All sensors' if page=='Sensors' else page)
        m = self.monitor
        self.subtitle.set_text({'Overview':m.cpu+'   ·   Linux '+platform.release(),
            'CPU':m.cpu,'Graphics':'  /  '.join(m.gpus.values()) or 'No DRM graphics device detected',
            'Memory':'Physical memory and swap usage','Storage':'Drive activity, temperatures and endurance',
            'Battery':'Health is full capacity divided by original design capacity.',
            'Fan Control':'Beta · Thermal profiles and maximum speed on supported fans.',
            'Sensors':'All available readings with statistics since launch or the last reset.'}[page])
        self.grid.set_visible(page=='Overview')
        self.fan_panel.set_visible(page=='Fan Control')
        
        self.search.set_text('')
        self.layout = None
        self.scroll.get_vadjustment().set_value(0)
        self.render()

    def line(self,fields,header=False):
        row = box(gap=5,css='heading' if header else 'row')
        widgets = []
        for i,text in enumerate(fields):
            w = label(text,'' if header or i==0 else 'current' if i==1 else 'muted',i==0,i>0)
            if i:
                w.set_max_width_chars(1)
                w.set_size_request(112,-1)
            row.append(w)
            widgets.append(w)
        return row,widgets

    def sensor_group(self, table, section, group, collapsed):
        # The NVMe snapshot time changes even when the controller stays the same.
        identity = (section, group.partition('   /   ')[0] if group.startswith('NVMe SMART') else group)
        header = styled(Gtk.ToggleButton(), 'group')
        header.set_cursor_from_name('pointer')
        content = box(gap=8)
        arrow = Gtk.Image()
        content.append(arrow)
        content.append(label(section+'   /   '+group, expand=True))
        header.set_child(content)
        rows = box(True)

        def toggle(button):
            expanded = button.get_active()
            if expanded:
                collapsed.discard(identity)
            else:
                collapsed.add(identity)
            rows.set_visible(expanded)
            arrow.set_from_icon_name('pan-down-symbolic' if expanded else 'pan-end-symbolic')

        header.set_active(identity not in collapsed)
        toggle(header)
        header.connect('toggled', toggle)
        table.append(header)
        table.append(rows)
        return rows

    def selected_fan(self):
        pos = self.fan_select.get_selected()
        targets = list(self.fan_controls)
        return targets[pos] if pos < len(targets) else None

    def show_fan_mode(self):
        target = self.selected_fan()
        manual = target is not None and self.fan_controls[target][1] == 1
        self.fan_mode.set_text(('Manual' if manual else 'Automatic') if target else 'Unavailable')
        self.max_fan.set_sensitive(target is not None)
        self.auto_fan.set_sensitive(manual)
        self.fan_hint.set_text(
            'Max Fan requests full speed for the selected fan. Manual mode can remain active after exit. '
            'Choose Restore Auto before closing.' if target else
            'Max Fan requires a supported, readable fan control. This system exposes no compatible controls.')

    def refresh_fans(self):
        if self.fan_busy:
            return
        controls = fan_controls()
        selected = self.selected_fan()
        if list(controls) != list(self.fan_controls):
            self.fan_controls = controls
            self.fan_select.set_model(Gtk.StringList.new([title for title,_ in controls.values()]))
            if selected in controls:
                self.fan_select.set_selected(list(controls).index(selected))
            self.fan_result.set_visible(False)
        self.fan_controls = controls
        self.fan_select.set_visible(bool(controls))
        self.show_fan_mode()

    def change_fan(self, maximum):
        target = self.selected_fan()
        if target is None or self.fan_busy or self.changing_profile:
            return
        self.fan_busy = True
        self.fan_bar.set_sensitive(False)
        self.profile_controls.set_sensitive(False)
        self.fan_result.set_text('Requesting maximum speed…' if maximum else 'Restoring automatic cooling…')
        self.fan_result.set_visible(True)

        def complete(message):
            self.fan_busy = False
            self.fan_bar.set_sensitive(True)
            self.profile_controls.set_sensitive(True)
            self.refresh_fans()
            self.fan_result.set_text(message)
            self.fan_result.set_visible(bool(message))

        def worker():
            try:
                set_fan_mode(target,maximum)
                GLib.idle_add(complete,'')
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                GLib.idle_add(complete,str(exc))

        threading.Thread(target=worker,daemon=True).start()

    def profile_selection(self, *_):
        if self.profile_state is None:
            return
        current,choices = self.profile_state
        pos = self.profile_choices.get_selected()
        self.apply_profile.set_sensitive(not self.changing_profile and pos < len(choices)
                                         and choices[pos] != current)

    def refresh_profiles(self):
        if self.changing_profile:
            return
        state = thermal_profiles()
        if state == self.profile_state:
            return
        current,choices = self.profile_state = state
        available = bool(current and choices)
        self.profile_controls.set_visible(available)
        self.profile_status.set_text('Active · '+current.capitalize() if current else 'Monitoring only')
        if available:
            self.profile_note.set_text('Changing the system profile can '
                                       'affect noise, performance and battery life. Your desktop may override it.')
            self.profile_choices.set_model(Gtk.StringList.new([s.capitalize() for s in choices]))
            pos = choices.index(current) if current in choices else Gtk.INVALID_LIST_POSITION
            self.profile_choices.set_selected(pos)
        else:
            self.profile_note.set_text('No supported thermal profiles detected. Available fan speeds and '
                                       'temperatures are shown below.')
        self.profile_selection()

    def change_profile(self):
        current,choices = self.profile_state
        pos = self.profile_choices.get_selected()
        if self.changing_profile or pos >= len(choices) or choices[pos] == current:
            return
        target = choices[pos]
        self.changing_profile = True
        self.fan_bar.set_sensitive(False)
        self.profile_controls.set_sensitive(False)
        self.profile_result.set_text('Applying profile…')
        self.profile_result.set_visible(True)

        def complete(message):
            self.changing_profile = False
            self.fan_bar.set_sensitive(True)
            self.refresh_fans()
            self.profile_state = None
            self.profile_controls.set_sensitive(True)
            self.refresh_profiles()
            self.profile_result.set_text(message)
            self.profile_result.set_visible(bool(message))

        def worker():
            try:
                apply_thermal_profile(target)
                GLib.idle_add(complete,'')
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                GLib.idle_add(complete,str(exc))

        threading.Thread(target=worker,daemon=True).start()

    def render(self):
        missing = False
        for b,dev in zip(self.smart_buttons,self.monitor.nvme):
            needed = not any('SMART · '+dev+'   /   ' in k[1] for k in self.stats)
            b.set_visible(needed)
            missing |= needed
        self.smartbar.set_visible(self.page=='Storage' and missing)
        query = self.search.get_text().casefold()
        if self.page=='Fan Control':
            self.refresh_profiles()
            self.refresh_fans()
        keys = [k for k in self.stats if (self.page in ('Overview','Sensors') or self.page==k[0]
                or (self.page=='Fan Control' and self.stats[k].unit in ('RPM','°C')))
                and query in ' '.join(k).casefold()]
        fan_groups = {k[:2] for k in keys if self.stats[k].unit=='RPM'} if self.page=='Fan Control' else set()
        keys.sort(key=lambda k:(k[:2] not in fan_groups, list(PAGES).index(k[0]),
                                0 if 'SMART' in k[1] or k[1]=='Utilization' else 1,
                                k[1], self.page=='Fan Control' and self.stats[k].unit!='RPM'))
        self.count.set_text(f'Sensor readings   ·   {len(keys)}')
        if keys != self.layout or query != self.last_query:
            if query != self.last_query:
                self.filter_collapsed.clear()
                self.last_query = query
            collapsed = self.filter_collapsed if query else self.collapsed
            self.layout = keys
            table = box(True)
            self.cells = {}
            previous = None
            for key in keys:
                section,group,name = key
                if previous!=(section,group):
                    rows = self.sensor_group(table,section,group,collapsed)
                    previous = section,group
                row,widgets = self.line([name,'','','',''])
                widgets[0].set_tooltip_text(name)
                self.cells[key] = widgets[1:]
                rows.append(row)
            if not keys:
                table.append(label('No matching readings' if query else 'No readings available','row'))
            self.scroll.set_child(table)
        for k in keys:
            for w,v in zip(self.cells[k],self.stats[k].fields()):
                w.set_text(v)
                w.set_tooltip_text(v)
        if self.page=='Overview':
            self.overview()

    def overview(self):
        def find(section,name,group=''):
            return next((v for (s,g,n),v in self.stats.items()
                         if s==section and n==name and group in g),None)
        def value(*args):
            stat = find(*args)
            return fmt(stat.value,stat.unit) if stat else '—'
        def reading(section,unit):
            return next(((n,v) for (s,g,n),v in self.stats.items()
                         if s==section and v.unit==unit and ' · crit' not in n),('',None))

        cpu_temp = (find('CPU','Package id 0') or find('CPU','Tctl') or
                    find('CPU','Tdie') or reading('CPU','°C')[1] or find('Sensors','CPU'))
        cpu_info = ('Temperature   '+fmt(cpu_temp.value,cpu_temp.unit) if cpu_temp
                    else self.monitor.cpu)
        gpu_name = 'GPU clock'
        gpu = find('Graphics','Actual clock')
        if not gpu:
            gpu_name,gpu = 'GPU load',find('Graphics','GPU load')
        if not gpu:
            gpu_name,gpu = 'GPU temperature',reading('Graphics','°C')[1]
        gpu_desc = next((g.split('   ·   ',1)[-1] for (s,g,n),v in self.stats.items()
                         if gpu is v and g.startswith('card')),None)
        gpu_desc = gpu_desc or next(iter(self.monitor.gpus.values()),'No device')
        drive_temp = find('Storage','Composite','nvme') or reading('Storage','°C')[1]
        storage = ('Drive temperature',drive_temp,'Available   '+value('Storage','Available'))
        if self.monitor.nvme and drive_temp:
            storage = ('SSD temperature',drive_temp,'Est. life   '+value('Storage','Estimated life remaining')
                       +'   ·   '+value('Storage','Available')+' free')
        elif not drive_temp:
            storage = ('Storage free',find('Storage','Available'),'Root filesystem')
        battery = ('Battery',find('Battery','Charge'),'Health   '+value('Battery','Health')
                   +'   ·   '+value('Battery','Status'))
        if not battery[1]:
            battery = ('Swap used',find('Memory','Used','Swap'),'Total   '+value('Memory','Total','Swap'))
        fan_name,fan = reading('Sensors','RPM')
        if find('Sensors','CPU Fan'):
            fan_name,fan = 'CPU Fan',find('Sensors','CPU Fan')
        sensor = (fan_name,fan,'Fan speed')
        if not fan:
            name,temp = reading('Sensors','°C')
            sensor = ('Temperature',temp,name) if temp else ('Sensors',None,'No fan or thermal data')
        details = [
            ('CPU load',find('CPU','Total'),cpu_info),
            (gpu_name if gpu else 'Graphics',gpu,gpu_desc.split('[')[-1].rstrip(']')),
            ('Memory',find('Memory','Utilization'),value('Memory','Used','RAM')+' used'),
            storage,battery,sensor]
        for (title,main,sub,graph,color),(name,stat,desc) in zip(self.cards,details):
            title.set_text(name)
            main.set_text(fmt(stat.value,stat.unit) if stat else '—')
            sub.set_text(desc)
            sub.set_tooltip_text(desc)
            graph.set_paintable(chart(stat.history,color,stat.unit=='%') if stat else None)

    def notify_user(self,text):
        self.notice.set_text(text)
        self.notice.set_tooltip_text(text)
        self.notice.set_visible(bool(text))

    def tick(self):
        if not self.paused and not self.pending:
            self.pending = True
            def collect():
                try:
                    GLib.idle_add(self.accept,self.monitor.sample(),None)
                except Exception as e:
                    GLib.idle_add(self.accept,{},str(e))
            threading.Thread(target=collect,daemon=True).start()
        return True

    def accept(self,rows,error):
        self.pending = False
        if self.paused:
            return
        if error:
            self.notify_user('Sampling failed · '+error)
            return
        for key in list(self.smart):
            if any(k[1].startswith(key[1]+'   /   ') for k in rows):
                del self.smart[key]
        rows.update(self.smart)
        self.stats = {k:self.stats[k] if k in self.stats else Stats() for k in rows}
        for k,v in rows.items():
            self.stats[k].update(*v)
        self.render()

    def reset(self):
        for k,s in self.stats.items():
            self.stats[k] = Stats()
            self.stats[k].update(s.value,s.unit)
        self.render()

    def toggle(self):
        self.paused = not self.paused
        self.pause.get_child().get_first_child().set_from_icon_name(
            'media-playback-start-symbolic' if self.paused else 'media-playback-pause-symbolic')
        self.pause.text.set_text('Resume' if self.paused else 'Pause')
        self.live.set_text('Ⅱ  Paused' if self.paused else '●  Live   ·   2 s')
        self.tick()

    def export(self):
        dialog = Gtk.FileChooserNative.new('Save sensor report',self,Gtk.FileChooserAction.SAVE,'Save','Cancel')
        dialog.set_current_name('linux-hardware-monitor-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.csv')
        snapshot = [[*k,*self.stats[k].fields()] for k in self.layout]
        def save(d,response):
            if response==Gtk.ResponseType.ACCEPT:
                try:
                    with open(d.get_file().get_path(),'w',newline='') as stream:
                        writer = csv.writer(stream)
                        writer.writerow(['Component','Group',*HEADERS])
                        writer.writerows(snapshot)
                    self.notify_user('Saved '+str(len(snapshot))+' readings')
                except (OSError,TypeError) as exc:
                    self.notify_user(str(exc))
            d.destroy()
        dialog.connect('response',save)
        dialog.show()

    def check_smart(self,dev):
        nvme = next((p for p in ['/usr/sbin/nvme','/usr/bin/nvme'] if Path(p).is_file()),None)
        if not nvme:
            self.smartnote.set_text('Install nvme-cli to read SMART data.')
            return
        for b in self.smart_buttons:
            b.set_sensitive(False)
        self.smartnote.set_text('Reading drive health…')
        def worker():
            try:
                cmd = [nvme,'smart-log','/dev/'+dev,'-o','json']
                result = subprocess.run(cmd,capture_output=True,timeout=10)
                if result.returncode and Path('/usr/bin/pkexec').exists():
                    result = subprocess.run(['/usr/bin/pkexec',*cmd],capture_output=True,timeout=90)
                if result.returncode:
                    raise ValueError('Drive access denied or SMART request failed.')
                rows = {('Storage','NVMe SMART · '+dev,k):(v,u)
                        for k,v,u in smart_rows(json.loads(result.stdout))}
                if not rows:
                    raise ValueError('No supported SMART fields found.')
                GLib.idle_add(finish,rows,'Snapshot taken at '+datetime.datetime.now().strftime('%H:%M:%S'))
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                GLib.idle_add(finish,{},str(exc))
        def finish(rows,message):
            for b in self.smart_buttons:
                b.set_sensitive(True)
            self.smartnote.set_text(message)
            self.smart.update(rows)
            for key,pair in rows.items():
                self.stats[key] = Stats()
                self.stats[key].update(*pair)
            self.render()
        threading.Thread(target=worker,daemon=True).start()


if __name__=='__main__':
    GLib.set_prgname(APP_ID)
    GLib.set_application_name('Linux Hardware Monitor')
    Gtk.Window.set_default_icon_name(APP_ID)
    app = Gtk.Application(application_id=APP_ID)
    app.connect('activate',lambda a:(a.get_active_window() or Dashboard(a)).present())
    app.run(None)
