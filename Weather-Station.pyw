"""Weather dashboard. Tuya cloud credentials are Windows-DPAPI protected.
Measurements are stored locally from the time this app starts collecting them.
"""
import importlib.machinery
import base64
import csv
import json
import math
import os
import sqlite3
import sys
import threading
import time
import tkinter as tk
from contextlib import closing
from tkinter import filedialog, messagebox, ttk
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

setup = importlib.machinery.SourceFileLoader('weather_setup', str(Path(__file__).with_name('Setup-Weather-Station.pyw'))).load_module()
BASE = setup.DATA_ROOT
HISTORY = BASE / 'history' / 'history.sqlite3'
PREFS = BASE / 'config' / 'preferences.json'
FORECAST_CACHE = BASE / 'config' / 'forecast-cache.json'
BG = '#0c111b'
PANEL = '#172234'
PANEL2 = '#1c2b40'
TEXT = '#f1f5fb'
MUTED = '#9bacc1'
ACCENT = '#82e0c3'
BLUE = '#92b8fb'
ORANGE = '#f0b47f'
VERSION = '1.4.2'


def write_json(path, value):
    """Replace local settings only after the complete file was written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def aggregate_history(rows, seconds):
    """Average actual samples per sensor and local hour/day for longer views."""
    if seconds == 86400:
        return rows
    grouped = {}
    for stamp, sensor, temp, humidity in rows:
        dt = datetime.fromtimestamp(stamp)
        start = dt.replace(minute=0, second=0, microsecond=0)
        if seconds == 30 * 86400:
            start = start.replace(hour=0)
        key = (int(start.timestamp()), sensor)
        bucket = grouped.setdefault(key, ([], []))
        for value, values in ((temp, bucket[0]), (humidity, bucket[1])):
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                values.append(value)
    return [(stamp, sensor, sum(t)/len(t) if t else None, sum(h)/len(h) if h else None)
            for (stamp, sensor), (t, h) in sorted(grouped.items())]


def number(value):
    return value / 10 if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def search_cities(query):
    from urllib.parse import urlencode
    from urllib.request import urlopen
    url = 'https://geocoding-api.open-meteo.com/v1/search?' + urlencode({'name': query, 'count': 8, 'language': 'en', 'format': 'json'})
    with urlopen(url, timeout=8) as response:
        data = json.loads(response.read(256000).decode('utf-8'))
    return [x for x in data.get('results', []) if isinstance(x, dict) and 'latitude' in x and 'longitude' in x]


def reverse_place(location):
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen
    url = 'https://nominatim.openstreetmap.org/reverse'
    params = urlencode({'lat': location[0], 'lon': location[1], 'format': 'jsonv2', 'zoom': 10, 'addressdetails': 1})
    req = Request(url + '?' + params, headers={'User-Agent': 'PersonalWeatherDashboard/1.1.8 (desktop user-initiated place lookup)'})
    with urlopen(req, timeout=8) as response:
        data = json.loads(response.read(256000).decode('utf-8'))
    address = data.get('address', {})
    city = next((address.get(k) for k in ('city', 'town', 'village', 'municipality', 'county') if address.get(k)), None)
    if not city:
        return None
    return ', '.join(dict.fromkeys([city] + ([address['country']] if address.get('country') else [])))


def get_forecast(location):
    from urllib.parse import urlencode
    from urllib.request import urlopen
    # Six days supply the following sunrise for the fifth displayed night.
    params = {'latitude': location[0], 'longitude': location[1], 'daily': 'weather_code,sunrise,sunset', 'hourly': 'temperature_2m,relative_humidity_2m', 'timezone': 'auto', 'forecast_days': 6}
    with urlopen('https://api.open-meteo.com/v1/forecast?' + urlencode(params), timeout=12) as response:
        return json.loads(response.read(256000).decode('utf-8'))


def weather_description(code):
    descriptions = {0:'Clear', 1:'Mostly clear', 2:'Partly cloudy', 3:'Overcast', 45:'Fog', 48:'Freezing fog', 51:'Light drizzle', 53:'Drizzle', 55:'Heavy drizzle', 56:'Freezing drizzle', 57:'Freezing drizzle', 61:'Light rain', 63:'Rain', 65:'Heavy rain', 66:'Freezing rain', 67:'Freezing rain', 71:'Light snow', 73:'Snow', 75:'Heavy snow', 77:'Snow grains', 80:'Light showers', 81:'Showers', 82:'Heavy showers', 85:'Snow showers', 86:'Heavy snow showers', 95:'Thunderstorm', 96:'Thunderstorm with hail', 97:'Heavy thunderstorm', 99:'Thunderstorm with hail'}
    return descriptions.get(code, 'Weather unavailable')


def weather_icon_name(code):
    mapping = {0:'sun', 1:'sun', 2:'partly-cloudy', 3:'cloud', 45:'fog', 48:'freezing-fog', 51:'drizzle', 53:'drizzle', 55:'drizzle', 56:'freezing-rain', 57:'freezing-rain', 61:'rain', 63:'rain', 65:'rain', 66:'freezing-rain', 67:'freezing-rain', 71:'snow', 73:'snow', 75:'snow', 77:'snow', 80:'showers', 81:'showers', 82:'showers', 85:'snow-showers', 86:'snow-showers', 95:'storm', 96:'hail', 97:'storm', 99:'hail'}
    return mapping.get(code, 'unknown')


def daily_humidity(response):
    hourly = response.get('hourly', {}) if isinstance(response, dict) else {}
    times = hourly.get('time', []) if isinstance(hourly, dict) else []
    values = hourly.get('relative_humidity_2m', []) if isinstance(hourly, dict) else []
    if not isinstance(times, list) or not isinstance(values, list): return {}
    grouped = {}
    for stamp, value in zip(times, values):
        if isinstance(stamp, str) and len(stamp) >= 10 and isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100:
            grouped.setdefault(stamp[:10], []).append(value)
    return {day: round(sum(vals) / len(vals)) for day, vals in grouped.items() if len(vals) >= 18}


def day_night_temperatures(response):
    """Day maximum between sunrise/sunset; night minimum until next sunrise."""
    import math
    daily = response.get('daily', {}) if isinstance(response, dict) else {}
    hourly = response.get('hourly', {}) if isinstance(response, dict) else {}
    dates = daily.get('time', []) if isinstance(daily, dict) else []
    rises = daily.get('sunrise', []) if isinstance(daily, dict) else []
    sets = daily.get('sunset', []) if isinstance(daily, dict) else []
    times = hourly.get('time', []) if isinstance(hourly, dict) else []
    values = hourly.get('temperature_2m', []) if isinstance(hourly, dict) else []
    if not all(isinstance(x, list) for x in (dates, rises, sets, times, values)): return {}
    samples = []
    for timestamp, value in zip(times, values):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value): continue
        try: samples.append((datetime.fromisoformat(timestamp), value))
        except (TypeError, ValueError): continue
    out = {}
    for i, date in enumerate(dates[:5]):
        try:
            rise = datetime.fromisoformat(rises[i])
            sunset = datetime.fromisoformat(sets[i])
            next_rise = datetime.fromisoformat(rises[i + 1])
            if not rise < sunset < next_rise: continue
            daylight = [v for t, v in samples if rise <= t < sunset]
            overnight = [v for t, v in samples if sunset <= t < next_rise]
        except (IndexError, TypeError, ValueError):
            continue
        out[date] = (max(daylight) if len(daylight) >= 4 else None, min(overnight) if len(overnight) >= 4 else None)
    return out


def convert_properties(props):
    raw = {str(p.get('code', '')).lower(): p.get('value') for p in props if isinstance(p, dict)}
    result = {'indoor_temp': number(raw.get('intemp')), 'indoor_hum': number(raw.get('inhum')), 'comfort': raw.get('com'), 'battery_codes': parse_battery_codes(raw.get('battery'))}
    for channel in (1, 2, 3):
        result[f'out{channel}_temp'] = number(raw.get(f'ch{channel}temp'))
        result[f'out{channel}_hum'] = number(raw.get(f'ch{channel}hum'))
    return result


def parse_battery_codes(raw):
    """Return raw indexed codes only when the observed four-pair format fits."""
    if not isinstance(raw, str): return {}
    try:
        value = base64.b64decode(raw, validate=True)
    except Exception:
        return {}
    if len(value) != 8 or list(value[::2]) != [0, 1, 2, 3]: return {}
    return {value[i]: value[i + 1] for i in range(0, 8, 2)}


def record_history(values, enabled):
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(HISTORY) as db:
        db.execute('CREATE TABLE IF NOT EXISTS samples (recorded INTEGER, sensor TEXT, temp REAL, humidity REAL)')
        stamp = int(time.time())
        rows = [('indoor', values.get('indoor_temp'), values.get('indoor_hum'))]
        rows += [(f'out{n}', values.get(f'out{n}_temp'), values.get(f'out{n}_hum')) for n in enabled]
        db.executemany('INSERT INTO samples VALUES (?, ?, ?, ?)', [(stamp, sensor, temp, hum) for sensor, temp, hum in rows if temp is not None or hum is not None])


def label(parent, text='', size=11, color=TEXT, bg=BG, bold=False, **kw):
    return tk.Label(parent, text=text, fg=color, bg=bg, font=('Segoe UI', size, 'bold' if bold else 'normal'), **kw)


def button(parent, text, cmd, bg=PANEL2, fg=TEXT):
    return tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, activebackground='#36516c', activeforeground=TEXT, font=('Segoe UI', 10, 'bold'), relief='flat', bd=0, padx=15, pady=9, cursor='hand2')


class Dashboard(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Weather Station')
        self.geometry('1050x900')
        self.minsize(800, 620)
        self.configure(bg=BG)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.busy = False
        self.closing = False
        self.props = []
        self.values = {}
        self.credentials = None
        self.sensor_vars = {}
        self.forecast_location = None
        self.forecast_name = None
        self.forecast_needs_name = False
        self.last_forecast_at = 0
        self.forecast_request_id = 0
        self.forecast_updated_at = None
        self.forecast_has_data = False
        self.forecast_problem = None
        self.station_updated_at = None
        self.station_problem = None
        self.sensor_names = {}
        try:
            pref = json.loads(PREFS.read_text(encoding='utf-8'))
            self.enabled = {x for x in pref.get('sensors', [1]) if x in (1, 2, 3)} or {1}
            names = pref.get('sensor_names', {})
            if isinstance(names, dict):
                self.sensor_names = {str(n): str(names.get(str(n), '')).strip()[:40] for n in (1, 2, 3)}
            if 'forecast_lat' in pref and 'forecast_lon' in pref:
                self.forecast_location = (float(pref['forecast_lat']), float(pref['forecast_lon']))
                self.forecast_name = pref.get('forecast_name') or f"{self.forecast_location[0]:g}, {self.forecast_location[1]:g}"
                coordinates_name = f"{self.forecast_location[0]:g}, {self.forecast_location[1]:g}"
                self.forecast_needs_name = not pref.get('forecast_name') or pref.get('forecast_name') == coordinates_name
        except Exception:
            self.enabled = {1}
        self.status = tk.StringVar(value='Connecting to your weather station…')
        self.detail = tk.StringVar(value='TUYA CLOUD  ·  PRIVATE DASHBOARD')
        self.freshness = tk.StringVar(value='Station: waiting for first reading')
        self.forecast_freshness = tk.StringVar(value='Forecast: waiting for first update')
        self.build()
        self.load_forecast_cache()
        self.update_freshness()
        if self.forecast_needs_name:
            self.after(500, self.find_saved_place_name)
        if setup.DEVELOPER_FILE.exists():
            try:
                self.credentials = setup.load_developer()
                self.after(150, self.refresh)
            except Exception:
                self.show_setup('Saved credentials could not be opened. Open setup to reconnect.')
        else:
            self.show_setup('Connect your Tuya project to start viewing readings.')

    def build(self):
        shell = tk.Frame(self, bg=BG)
        shell.pack(fill='both', expand=True, padx=32, pady=24)
        top = tk.Frame(shell, bg=BG)
        top.pack(fill='x')
        title = tk.Frame(top, bg=BG)
        title.pack(side='left', fill='x', expand=True)
        label(title, 'YOUR WEATHER', 10, ACCENT, bold=True).pack(anchor='w')
        label(title, 'Weather Station', 27, TEXT, bold=True).pack(anchor='w', pady=(0, 2))
        tk.Label(title, textvariable=self.detail, fg=MUTED, bg=BG, font=('Segoe UI', 9, 'bold')).pack(anchor='w')
        button(top, 'Refresh', self.manual_refresh, ACCENT, '#10251f').pack(side='right', padx=(10, 0))
        button(top, 'Trends', self.open_trends).pack(side='right', padx=(10, 0))
        button(top, 'Settings', self.settings).pack(side='right')

        status = tk.Frame(shell, bg='#142a2a')
        status.pack(fill='x', pady=(22, 18))
        self.status_dot = tk.Label(status, text='●', fg=MUTED, bg='#142a2a', font=('Segoe UI', 10)); self.status_dot.pack(side='left', padx=(14, 8), pady=10)
        tk.Label(status, textvariable=self.status, fg='#d8f2eb', bg='#142a2a', font=('Segoe UI', 10), anchor='w').pack(side='left', fill='x', expand=True, padx=(0, 12))
        tk.Label(status, textvariable=self.freshness, fg=MUTED, bg='#142a2a', font=('Segoe UI', 9), anchor='e').pack(side='right', padx=(0, 14))
        self.setup_banner = tk.Frame(shell, bg=BG)

        overview = tk.Frame(shell, bg=BG)
        overview.pack(fill='x')
        label(overview, 'Live overview', 16, TEXT, bold=True).pack(side='left')
        label(overview, 'LATEST AVAILABLE VALUES', 9, MUTED, bold=True).pack(side='right', anchor='e')
        self.cards = tk.Frame(shell, bg=BG)
        self.cards.pack(fill='x', pady=(12, 0))
        self.inside = self.make_card(self.cards, 'INDOOR', 'Your indoor environment', ACCENT)
        self.inside.pack(side='left', fill='both', expand=True, padx=(0, 8))
        self.outside = self.make_card(self.cards, 'OUTDOOR', 'Sensor 1', BLUE)
        self.outside.pack(side='left', fill='both', expand=True, padx=(8, 0))

        self.lower = tk.Frame(shell, bg=BG)
        self.lower.pack(fill='both', expand=True, pady=(16, 0))
        self.lower.configure(height=145)
        self.lower.pack_propagate(False)
        self.extra = tk.Frame(self.lower, bg=PANEL, padx=20, pady=17)
        self.extra.pack(side='left', fill='both', expand=True, padx=(0, 8))
        details_header = tk.Frame(self.extra, bg=PANEL); details_header.pack(fill='x')
        self.details_button = button(details_header, 'View station data', self.show_raw, PANEL2, TEXT)
        self.details_button.configure(pady=4)
        self.details_button.pack(side='right')
        label(details_header, 'Station details', 14, TEXT, PANEL, True).pack(side='left')
        self.details_body = tk.Frame(self.extra, bg=PANEL)
        self.details_body.pack(fill='both', expand=True, pady=(6, 0))
        panel = tk.Frame(self.lower, bg=PANEL, padx=20, pady=17)
        panel.pack(side='left', fill='both', expand=True, padx=(8, 0))
        label(panel, 'Your weather history', 14, TEXT, PANEL, True).pack(anchor='w')
        label(panel, 'Trends build as the app collects readings.', 10, MUTED, PANEL, justify='left').pack(anchor='w', pady=(8, 8))
        button(panel, 'Explore trends  →', self.open_trends, '#274338', ACCENT).pack(anchor='w')
        forecast_head = tk.Frame(shell, bg=BG)
        forecast_head.pack(fill='x', pady=(14, 7))
        label(forecast_head, 'Five-day forecast', 14, TEXT, bold=True).pack(side='left')
        label(forecast_head, '  ·  Open-Meteo / CC BY 4.0  ·  © OpenStreetMap contributors', 9, MUTED).pack(side='left', anchor='s', pady=3)
        button(forecast_head, 'Forecast location', self.forecast_settings).pack(side='right')
        self.forecast_location_label = tk.StringVar(value=self.forecast_name or 'No location selected')
        tk.Label(shell, textvariable=self.forecast_location_label, fg=MUTED, bg=BG, font=('Segoe UI', 10), anchor='w').pack(fill='x', pady=(0, 6))
        tk.Label(shell, textvariable=self.forecast_freshness, fg=MUTED, bg=BG, font=('Segoe UI', 9), anchor='w').pack(fill='x', pady=(0, 4))
        self.forecast_cards = tk.Frame(shell, bg=BG)
        self.forecast_cards.pack(fill='x')
        self.forecast_status = tk.StringVar(value='Set the station location to request a forecast from Open-Meteo.')
        tk.Label(self.forecast_cards, textvariable=self.forecast_status, bg=PANEL, fg=MUTED, font=('Segoe UI', 10), anchor='w', padx=14, pady=14).pack(fill='x')
        footer = tk.Frame(shell, bg=BG); footer.pack(fill='x', pady=(10, 0))
        label(footer, '* Battery state is inferred; verify in Smart Life.  •  History stays on this computer', 9, MUTED).pack(side='left')
        label(footer, 'v' + VERSION, 9, MUTED).pack(side='right')

    def make_card(self, parent, title, caption, color):
        box = tk.Frame(parent, bg=PANEL, padx=23, pady=19)
        top = tk.Frame(box, bg=PANEL); top.pack(fill='x')
        label(top, title, 10, color, PANEL, True).pack(side='left')
        box.battery = label(top, 'Battery unknown', 9, MUTED, PANEL, compound='left')
        box.battery.pack(side='right')
        box.caption = label(box, caption, 10, MUTED, PANEL)
        box.caption.pack(anchor='w', pady=(3, 15))
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill='x')
        left = tk.Frame(row, bg=PANEL); left.pack(side='left', fill='x', expand=True)
        right = tk.Frame(row, bg=PANEL); right.pack(side='left', fill='x', expand=True)
        box.temp = label(left, '—', 27, TEXT, PANEL, True); box.temp.pack(anchor='w')
        label(left, 'TEMPERATURE', 9, MUTED, PANEL, True).pack(anchor='w')
        box.hum = label(right, '—', 27, TEXT, PANEL, True); box.hum.pack(anchor='w')
        label(right, 'HUMIDITY', 9, MUTED, PANEL, True).pack(anchor='w')
        return box

    def show_setup(self, message):
        self.status.set(message)
        self.setup_banner.pack(fill='x', before=self.cards, pady=6)
        if not self.setup_banner.winfo_children():
            button(self.setup_banner, 'Open connection setup', self.open_setup, ACCENT, '#10251f').pack(anchor='w')

    def open_setup(self):
        # Existing setup retains the QR flow and Windows-encrypted credential handling.
        import subprocess
        if getattr(sys, 'frozen', False):
            subprocess.Popen([sys.executable, '--setup'])
        else:
            subprocess.Popen([sys.executable, str(Path(__file__).with_name('Setup-Weather-Station.pyw'))])
        self.status.set('Complete setup in the other window, then press Refresh here.')

    def manual_refresh(self):
        if self.forecast_location is not None:
            self.request_forecast(self.forecast_location)
        self.refresh()

    def refresh(self):
        if self.busy:
            return
        if not self.credentials:
            try:
                self.credentials = setup.load_developer()
            except Exception:
                self.show_setup('No saved developer connection. Open setup to connect.')
                return
        self.busy = True
        self.status.set('Refreshing from Tuya cloud…')
        credentials = dict(self.credentials)
        enabled = set(self.enabled)
        forecast_location = self.forecast_location
        forecast_due = forecast_location is not None and (not self.last_forecast_at or time.monotonic() - self.last_forecast_at >= 1800)
        if forecast_due:
            self.request_forecast(forecast_location)
        def run():
            try:
                import tinytuya
                cloud = tinytuya.Cloud(apiRegion=credentials['region'], apiKey=credentials['access_id'], apiSecret=credentials['access_secret'])
                response = cloud.cloudrequest('/v2.0/cloud/thing/' + quote(credentials['device_id'], safe='') + '/shadow/properties')
                if not isinstance(response, dict) or not response.get('success'):
                    code = str(response.get('code', response.get('Err', 'unknown'))) if isinstance(response, dict) else 'unknown'
                    if not code.lstrip('-').isdigit(): code = 'unknown'
                    self.ui(self.failed, 'Tuya cloud request failed (code ' + code + '). Check internet, project access and settings.')
                    return
                props = response.get('result', {}).get('properties', [])
                if not isinstance(props, list) or not props:
                    self.ui(self.failed, 'Tuya returned no weather properties.'); return
                values = convert_properties(props)
                history_error = False
                try:
                    record_history(values, enabled)
                except (OSError, sqlite3.Error):
                    history_error = True
                self.ui(self.apply_data, props, values, history_error)
            except Exception as exc:
                self.ui(self.failed, 'Could not refresh (' + type(exc).__name__ + '). Check internet and the Tuya project.')
        threading.Thread(target=run, daemon=True).start()

    def request_forecast(self, location):
        self.last_forecast_at = time.monotonic()
        self.forecast_request_id += 1
        request_id = self.forecast_request_id
        def run():
            try: self.ui(self.finish_forecast, location, request_id, get_forecast(location))
            except Exception: self.ui(self.finish_forecast, location, request_id, None)
        threading.Thread(target=run, daemon=True).start()

    def finish_forecast(self, location, request_id, response):
        if self.forecast_location != location or self.forecast_request_id != request_id:
            return
        if response is None:
            self.forecast_error('Open-Meteo forecast unavailable. Check your internet connection.')
        else:
            self.apply_forecast(response, location)

    def ui(self, fn, *args):
        if not self.closing:
            try: self.after(0, lambda: fn(*args))
            except RuntimeError: pass

    def failed(self, message):
        self.busy = False
        self.station_problem = message
        self.refresh_freshness_labels()
        self.status.set(message)
        if not self.closing:
            if hasattr(self, 'refresh_timer'): self.after_cancel(self.refresh_timer)
            self.refresh_timer = self.after(300000, self.refresh)

    def apply_data(self, props, values, history_error):
        self.busy = False
        self.props, self.values = props, values
        self.station_updated_at = time.time()
        self.station_problem = None
        self.refresh_freshness_labels()
        self.setup_banner.pack_forget()
        self.inside.temp.configure(text=self.format_value(values.get('indoor_temp'), '°'))
        self.inside.hum.configure(text=self.format_value(values.get('indoor_hum'), '%'))
        main_sensor = min(self.enabled)
        self.outside.caption.configure(text=self.sensor_name(main_sensor))
        self.outside.temp.configure(text=self.format_value(values.get(f'out{main_sensor}_temp'), '°'))
        self.outside.hum.configure(text=self.format_value(values.get(f'out{main_sensor}_hum'), '%'))
        self.update_battery(self.inside, values.get('battery_codes', {}).get(0), indoor=True)
        self.update_battery(self.outside, values.get('battery_codes', {}).get(main_sensor))
        self.detail.set('GALAXY WEATHER  ·  TUYA CLOUD')
        self.status.set('Updated ' + datetime.now().strftime('%H:%M') + ('  ·  Could not save local history' if history_error else '  ·  Readings collected locally'))
        self.render_details()
        if not self.closing:
            if hasattr(self, 'refresh_timer'): self.after_cancel(self.refresh_timer)
            self.refresh_timer = self.after(300000, self.refresh)

    @staticmethod
    def format_value(value, suffix):
        return '—' if value is None else f'{value:g}{suffix}'

    def sensor_name(self, n):
        return self.sensor_names.get(str(n)) or f'Outdoor sensor {n}'

    def refresh_freshness_labels(self):
        if self.station_updated_at:
            age = max(0, int((time.time()-self.station_updated_at)/60))
            stale = age >= 15 or bool(self.station_problem)
            self.freshness.set(('Station stale' if stale else 'Station updated') + f' · {age} min ago')
            self.status_dot.configure(fg=ORANGE if stale else ACCENT)
        else:
            self.freshness.set('Station: no current reading')
            self.status_dot.configure(fg=ORANGE if self.station_problem else MUTED)
        if self.forecast_updated_at:
            age = max(0, int((time.time()-self.forecast_updated_at)/60))
            stale = age >= 90 or bool(self.forecast_problem)
            self.forecast_freshness.set(('Forecast may be outdated' if stale else 'Forecast updated') + f' · {age} min ago' + (' · retry using Refresh' if self.forecast_problem else ''))
        else:
            self.forecast_freshness.set('Forecast: no saved update')

    def update_freshness(self):
        self.refresh_freshness_labels()
        if not self.closing:
            self.after(60000, self.update_freshness)

    def update_battery(self, card, code, indoor=False):
        # Code 4 matched two full icons in one user report; other values are
        # not verified, so never infer low or healthy status from them.
        name = 'full' if code == 4 else 'unknown'
        text = 'On battery or mains' if indoor and code == 4 else ''
        try:
            from PIL import Image, ImageTk
            path = Path(__file__).with_name('battery-icons') / (name + '.png')
            card.battery_image = ImageTk.PhotoImage(Image.open(path).convert('RGBA').resize((33, 18), Image.Resampling.LANCZOS))
            card.battery.configure(image=card.battery_image, text=(' ' + text) if text else '')
        except (OSError, ImportError):
            card.battery.configure(image='', text=text)

    def forecast_settings(self):
        win = tk.Toplevel(self); win.title('Forecast location'); win.configure(bg=BG); win.geometry('570x570')
        label(win, 'Forecast location', 20, TEXT, BG, True).pack(anchor='w', padx=24, pady=(20, 6))
        label(win, 'Search near the station, then select a matching place.\nSearch text and forecast coordinates go to Open-Meteo.', 10, MUTED, BG, justify='left').pack(anchor='w', padx=24)
        lat = tk.StringVar(value=str(self.forecast_location[0]) if self.forecast_location else '')
        lon = tk.StringVar(value=str(self.forecast_location[1]) if self.forecast_location else '')
        city = tk.StringVar()
        manual = tk.BooleanVar(value=False)
        state = {'timer': None, 'generation': 0, 'matches': [], 'selected': bool(self.forecast_location), 'name': self.forecast_name}
        note = tk.StringVar(value='Enter at least 2 characters to search.')
        search_frame = tk.Frame(win, bg=BG)
        search_frame.pack(fill='x', padx=24, pady=(12, 0))
        label(search_frame, 'CITY OR TOWN', 9, MUTED, BG, True).pack(anchor='w')
        search_entry = tk.Entry(search_frame, textvariable=city, bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief='flat', font=('Segoe UI', 11))
        search_entry.pack(fill='x', ipady=7, pady=(4, 4))
        tk.Label(search_frame, textvariable=note, bg=BG, fg=MUTED, anchor='w', font=('Segoe UI', 9)).pack(fill='x')
        results = tk.Listbox(search_frame, height=5, bg=PANEL, fg=TEXT, selectbackground='#316357', selectforeground=TEXT, relief='flat', font=('Segoe UI', 10), exportselection=False)
        results.pack(fill='x', pady=(5, 0))
        def display_results(generation, matches, error=False):
            if not win.winfo_exists() or generation != state['generation'] or manual.get(): return
            state['matches'] = matches
            results.delete(0, 'end')
            for item in matches:
                parts = [str(item.get(key, '')) for key in ('name', 'admin1', 'country') if item.get(key)]
                results.insert('end', ', '.join(dict.fromkeys(parts)))
            note.set('Search failed. Check internet or use coordinates.' if error else 'Select a location.' if matches else 'No matching places found.')
        def changed(*unused):
            state['generation'] += 1
            generation = state['generation']
            state['selected'] = False
            if state['timer']:
                win.after_cancel(state['timer']); state['timer'] = None
            results.delete(0, 'end')
            state['matches'] = []
            query = city.get().strip()
            if len(query) < 2:
                note.set('Enter at least 2 characters to search.'); return
            note.set('Searching…')
            def start():
                def run():
                    try:
                        matches = search_cities(query[:100]); self.ui(display_results, generation, matches, False)
                    except Exception:
                        self.ui(display_results, generation, [], True)
                threading.Thread(target=run, daemon=True).start()
            state['timer'] = win.after(700, start)
        city.trace_add('write', changed)
        def select_result(event=None):
            selected = results.curselection()
            if not selected or selected[0] >= len(state['matches']): return
            item = state['matches'][selected[0]]
            lat.set(str(item['latitude'])); lon.set(str(item['longitude']))
            state['name'] = results.get(selected[0])
            state['selected'] = True
            note.set('Location selected. Click Save and refresh.')
        results.bind('<<ListboxSelect>>', select_result)
        tk.Checkbutton(win, text='Enter latitude and longitude directly', variable=manual, bg=BG, fg=TEXT, selectcolor=PANEL2, activebackground=BG, activeforeground=TEXT, font=('Segoe UI', 10), command=lambda: manual_frame.pack(fill='x', padx=24, pady=(4, 0)) if manual.get() else manual_frame.pack_forget()).pack(anchor='w', padx=22, pady=(10, 0))
        manual_frame = tk.Frame(win, bg=BG)
        for title, var in [('Latitude', lat), ('Longitude', lon)]:
            row = tk.Frame(manual_frame, bg=BG); row.pack(fill='x', pady=(7, 0))
            label(row, title, 10, TEXT, BG, width=12, anchor='w').pack(side='left')
            tk.Entry(row, textvariable=var, bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief='flat', font=('Segoe UI', 11)).pack(side='left', fill='x', expand=True, ipady=5)
        def save():
            if not manual.get() and not state['selected']:
                messagebox.showinfo('Select a location', 'Select a city from the search results, or choose direct coordinates.', parent=win); return
            try:
                import math
                latitude, longitude = float(lat.get()), float(lon.get())
                if not math.isfinite(latitude) or not math.isfinite(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180: raise ValueError()
            except ValueError:
                messagebox.showerror('Invalid location', 'Enter valid decimal latitude and longitude.', parent=win); return
            try:
                try: preferences = json.loads(PREFS.read_text(encoding='utf-8'))
                except (OSError, ValueError): preferences = {}
                location_name = f'{latitude:g}, {longitude:g}' if manual.get() else state['name']
                preferences.update({'forecast_lat': latitude, 'forecast_lon': longitude, 'forecast_name': location_name})
                PREFS.parent.mkdir(parents=True, exist_ok=True)
                write_json(PREFS, preferences)
            except OSError:
                messagebox.showerror('Could not save', 'Windows could not save the forecast location.', parent=win); return
            new_location = (latitude, longitude)
            location_changed = new_location != self.forecast_location
            self.forecast_location = new_location
            self.forecast_name = location_name
            self.forecast_location_label.set(location_name)
            self.last_forecast_at = 0
            if location_changed:
                self.forecast_has_data = False
                self.forecast_updated_at = None
                self.forecast_problem = None
            self.refresh_freshness_labels()
            self.forecast_error('Forecast location saved. Refreshing from Open-Meteo…')
            win.destroy(); self.request_forecast(self.forecast_location)
            if manual.get(): self.find_saved_place_name()
        button(win, 'Save and refresh', save, ACCENT, '#10251f').pack(anchor='w', padx=24, pady=18)

    def find_saved_place_name(self):
        location = self.forecast_location
        if not location: return
        def run():
            try:
                name = reverse_place(location)
                if name: self.ui(self.remember_place_name, location, name)
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    def remember_place_name(self, location, name):
        if self.forecast_location != location: return
        try:
            try: pref = json.loads(PREFS.read_text(encoding='utf-8'))
            except (OSError, ValueError): pref = {}
            expected = f'{location[0]:g}, {location[1]:g}'
            if pref.get('forecast_name') not in (None, '', expected): return
            pref['forecast_name'] = name
            PREFS.parent.mkdir(parents=True, exist_ok=True)
            write_json(PREFS, pref)
        except OSError:
            return
        self.forecast_name = name
        self.forecast_location_label.set(name)

    def forecast_error(self, message):
        self.forecast_problem = message
        self.refresh_freshness_labels()
        if self.forecast_has_data:
            return
        for widget in self.forecast_cards.winfo_children(): widget.destroy()
        self.forecast_status.set(message)
        tk.Label(self.forecast_cards, textvariable=self.forecast_status, bg=PANEL, fg=MUTED, font=('Segoe UI', 10), anchor='w', padx=14, pady=14).pack(fill='x')

    def load_forecast_cache(self):
        try:
            cache = json.loads(FORECAST_CACHE.read_text(encoding='utf-8'))
            saved_at = float(cache['saved_at'])
            if tuple(cache['location']) != self.forecast_location or not math.isfinite(saved_at) or not 0 < saved_at <= time.time()+300:
                return
            self.apply_forecast(cache['response'], self.forecast_location, cached_at=saved_at)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
            return

    def apply_forecast(self, response, requested_location, cached_at=None):
        if self.forecast_location != requested_location:
            return
        daily = response.get('daily', {}) if isinstance(response, dict) else {}
        days = daily.get('time', []) if isinstance(daily, dict) else []
        if not isinstance(days, list) or not days:
            self.forecast_error('Open-Meteo returned no forecast for this location.')
            if cached_at is None:
                self.last_forecast_at = time.monotonic()
            return
        self.forecast_updated_at = cached_at if cached_at is not None else time.time()
        self.forecast_problem = None
        self.forecast_has_data = True
        self.refresh_freshness_labels()
        if cached_at is None:
            try:
                write_json(FORECAST_CACHE, {'location': list(requested_location), 'saved_at': self.forecast_updated_at, 'response': response})
            except (OSError, TypeError, ValueError):
                pass
        for widget in self.forecast_cards.winfo_children(): widget.destroy()
        def at(key, index):
            values = daily.get(key, [])
            return values[index] if isinstance(values, list) and index < len(values) else None
        def value(v):
            return '—' if v is None else str(v)
        unit = response.get('hourly_units', {}).get('temperature_2m', '°C')
        humidity_by_day = daily_humidity(response)
        day_night = day_night_temperatures(response)
        for i, date_str in enumerate(days[:5]):
            card = tk.Frame(self.forecast_cards, bg=PANEL, padx=10, pady=3)
            card.pack(side='left', fill='both', expand=True, padx=(0, 5))
            try:
                day = datetime.strptime(date_str, '%Y-%m-%d').strftime('%a %d %b')
            except (TypeError, ValueError):
                day = 'Forecast'
            code = at('weather_code', i)
            condition = weather_description(code)
            label(card, day, 9, MUTED, PANEL, True).pack(anchor='w')
            try:
                from PIL import Image, ImageTk
                icon_path = Path(__file__).with_name('weather-icons') / (weather_icon_name(code) + '.png')
                card.weather_icon = ImageTk.PhotoImage(Image.open(icon_path).convert('RGBA').resize((40, 30), Image.Resampling.LANCZOS))
                tk.Label(card, image=card.weather_icon, bg=PANEL, bd=0).pack(anchor='w')
            except (OSError, ImportError):
                pass
            label(card, condition, 10, TEXT, PANEL, wraplength=125, justify='left').pack(anchor='w', pady=(1, 1))
            daytime, nighttime = day_night.get(date_str, (None, None))
            label(card, 'Day ' + value(daytime) + ' / Night ' + value(nighttime) + ' ' + unit, 10, ACCENT, PANEL, True).pack(anchor='w')
            humidity = humidity_by_day.get(date_str)
            label(card, 'Avg humidity: ' + ('—' if humidity is None else str(humidity) + '%'), 9, MUTED, PANEL).pack(anchor='w', pady=(2, 0))
        if cached_at is None:
            self.last_forecast_at = time.monotonic()

    def render_details(self):
        for w in self.details_body.winfo_children(): w.destroy()
        comfort = self.values.get('comfort')
        comfort_text = str(comfort).replace('_', ' ').capitalize() if comfort is not None else 'Not reported'
        label(self.details_body, 'Indoor comfort:  ' + comfort_text, 10, TEXT, PANEL).pack(anchor='w')
        for n in sorted(self.enabled - {min(self.enabled)}):
            t = self.format_value(self.values.get(f'out{n}_temp'), '°C')
            h = self.format_value(self.values.get(f'out{n}_hum'), '%')
            label(self.details_body, f'{self.sensor_name(n)}:  {t}   /   {h}', 10, TEXT, PANEL).pack(anchor='w')

    def settings(self):
        win = tk.Toplevel(self); win.title('Dashboard settings'); win.configure(bg=BG); win.geometry('580x540')
        label(win, 'Dashboard settings', 21, TEXT, BG, True).pack(anchor='w', padx=26, pady=(22, 6))
        label(win, 'Choose the outdoor sensors you have connected.\nInactive channels may report placeholder values.', 10, MUTED, BG, justify='left').pack(anchor='w', padx=26, pady=(0, 12))
        vars = {}; names = {}
        for n in (1, 2, 3):
            vars[n] = tk.BooleanVar(value=n in self.enabled)
            names[n] = tk.StringVar(value=self.sensor_names.get(str(n), ''))
            row = tk.Frame(win, bg=BG); row.pack(fill='x', padx=25, pady=4)
            tk.Checkbutton(row, text=f'Outdoor sensor {n}', variable=vars[n], bg=BG, fg=TEXT, selectcolor=PANEL2, activebackground=BG, activeforeground=TEXT, font=('Segoe UI', 11)).pack(side='left')
            tk.Entry(row, textvariable=names[n], bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief='flat', font=('Segoe UI', 10)).pack(side='right', fill='x', expand=True, padx=(12, 0), ipady=5)
        label(win, 'Optional names (for example, Garden). Leave blank for defaults.', 9, MUTED, BG).pack(anchor='w', padx=26)
        label(win, 'The main OUTDOOR card shows the first selected sensor.\nOther selected sensors appear under Station details.', 9, MUTED, BG, justify='left').pack(anchor='w', padx=26, pady=8)
        def save():
            enabled = {n for n, var in vars.items() if var.get()}
            if not enabled:
                messagebox.showinfo('Select a sensor', 'Select at least one outdoor sensor.', parent=win); return
            sensor_names = {str(n): names[n].get().strip() for n in (1, 2, 3)}
            if any(len(name) > 40 or any(ord(c) < 32 for c in name) for name in sensor_names.values()):
                messagebox.showinfo('Check sensor names', 'Use up to 40 characters, without control characters.', parent=win); return
            try:
                PREFS.parent.mkdir(parents=True, exist_ok=True)
                try: preferences = json.loads(PREFS.read_text(encoding='utf-8'))
                except (OSError, ValueError): preferences = {}
                preferences['sensors'] = sorted(enabled)
                preferences['sensor_names'] = sensor_names
                write_json(PREFS, preferences)
            except OSError:
                messagebox.showerror('Could not save', 'Windows could not save sensor settings.', parent=win); return
            self.enabled = enabled
            self.sensor_names = sensor_names
            main_sensor = min(self.enabled)
            self.outside.caption.configure(text=self.sensor_name(main_sensor))
            if self.values:
                self.outside.temp.configure(text=self.format_value(self.values.get(f'out{main_sensor}_temp'), '°'))
                self.outside.hum.configure(text=self.format_value(self.values.get(f'out{main_sensor}_hum'), '%'))
                self.update_battery(self.outside, self.values.get('battery_codes', {}).get(main_sensor))
            self.render_details(); win.destroy()
        button(win, 'Save sensors', save, ACCENT, '#10251f').pack(anchor='w', padx=26, pady=12)
        button(win, 'Connection setup', self.open_setup).pack(anchor='w', padx=26, pady=4)
        def forget():
            if not messagebox.askyesno('Forget connection', 'Remove saved Tuya credentials from this computer? Historical readings will be kept.', parent=win): return
            try:
                setup.DEVELOPER_FILE.unlink(missing_ok=True); setup.SESSION_FILE.unlink(missing_ok=True)
            except OSError:
                messagebox.showerror('Could not remove', 'Windows could not delete the saved credentials.', parent=win); return
            self.credentials = None; win.destroy(); self.show_setup('Saved connection removed. Open setup to reconnect.')
        button(win, 'Forget saved connection', forget).pack(anchor='w', padx=26, pady=5)

    def show_raw(self):
        win = tk.Toplevel(self); win.title('Station data'); win.configure(bg=BG); win.geometry('620x600')
        label(win, 'Station data', 20, TEXT, BG, True).pack(anchor='w', padx=24, pady=(20, 6))
        label(win, 'Raw Tuya values · Unconnected channels may be placeholders', 10, MUTED).pack(anchor='w', padx=24, pady=(0, 12))
        box = tk.Text(win, bg=PANEL, fg=TEXT, font=('Consolas', 10), relief='flat', padx=14, pady=12, wrap='word')
        box.pack(fill='both', expand=True, padx=24, pady=(0, 24))
        for p in self.props:
            if isinstance(p, dict): box.insert('end', f"{p.get('code', '?')}  ·  DP {p.get('dp_id', p.get('dpId', '?'))}\n    {p.get('value', '—')}\n\n")
        box.configure(state='disabled')

    def open_trends(self):
        TrendWindow(self)

    def close(self):
        self.closing = True
        self.destroy()


class TrendWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title('Weather trends')
        self.geometry('1020x790')
        self.minsize(760, 600)
        self.configure(bg=BG)
        head = tk.Frame(self, bg=BG); head.pack(fill='x', padx=28, pady=(22, 8))
        label(head, 'WEATHER HISTORY', 10, ACCENT, BG, True).pack(anchor='w')
        label(head, 'Your trends', 25, TEXT, BG, True).pack(anchor='w')
        label(head, 'Collected on this computer while the app is running. All times are local.', 10, MUTED).pack(anchor='w', pady=(3, 0))
        toolbar = tk.Frame(self, bg=BG); toolbar.pack(fill='x', padx=28, pady=(4, 0))
        label(toolbar, 'TIME RANGE', 9, MUTED, BG, True).pack(side='left', padx=(0, 8))
        self.range_var = tk.StringVar(value='24 hours')
        selector = ttk.Combobox(toolbar, textvariable=self.range_var, state='readonly', values=('24 hours', '7 days', '30 days'), width=12)
        selector.pack(side='left'); selector.bind('<<ComboboxSelected>>', lambda event: self.redraw_charts())
        button(toolbar, 'Export all history to CSV', self.export_history).pack(side='right')
        self.trend_note = tk.StringVar(value='Individual readings')
        tk.Label(toolbar, textvariable=self.trend_note, fg=MUTED, bg=BG, font=('Segoe UI', 9)).pack(side='left', padx=12)
        self.tabs = ttk.Notebook(self); self.tabs.pack(fill='both', expand=True, padx=28, pady=(12, 24))
        self.charts = []
        for title, sensors in [('Indoor', ['indoor']), ('Outdoor', [f'out{n}' for n in sorted(app.enabled)])]:
            panel = tk.Frame(self.tabs, bg=BG); self.tabs.add(panel, text='  ' + title + '  ')
            canvas = tk.Canvas(panel, bg=BG, highlightthickness=0); canvas.pack(fill='both', expand=True)
            self.charts.append((canvas, sensors))
            canvas.bind('<Configure>', lambda event, c=canvas, s=sensors: self.draw(c, s))
            canvas.bind('<Motion>', lambda event, c=canvas: self.hover_point(c, event))
            canvas.bind('<Leave>', lambda event, c=canvas: self.clear_hover(c))
            self.after(100, lambda c=canvas, s=sensors: self.draw(c, s))
        self.after(60000, self.refresh_charts)

    def refresh_charts(self):
        self.redraw_charts()
        self.after(60000, self.refresh_charts)

    def redraw_charts(self):
        self.trend_note.set({'24 hours':'Individual readings', '7 days':'Hourly averages', '30 days':'Daily averages'}[self.range_var.get()])
        for canvas, sensors in self.charts:
            self.draw(canvas, sensors)

    def export_history(self):
        path = filedialog.asksaveasfilename(parent=self, title='Export all weather history', defaultextension='.csv',
                                            filetypes=[('CSV files', '*.csv')], initialfile='weather-history.csv')
        if not path:
            return
        try:
            if Path(path).resolve() == HISTORY.resolve():
                raise ValueError('Choose a different file from the history database.')
            with closing(sqlite3.connect(HISTORY)) as db:
                rows = db.execute('SELECT recorded, sensor, temp, humidity FROM samples ORDER BY recorded, sensor').fetchall()
            with open(path, 'w', newline='', encoding='utf-8-sig') as file:
                writer = csv.writer(file)
                writer.writerow(['local_time', 'sensor', 'temperature_c', 'humidity_percent'])
                for stamp, sensor, temp, humidity in rows:
                    # Restrict the exported sensor identifier to the app's fixed identifiers.
                    if sensor in ('indoor', 'out1', 'out2', 'out3'):
                        safe_values = [value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else '' for value in (temp, humidity)]
                        writer.writerow([datetime.fromtimestamp(stamp).astimezone().isoformat(timespec='seconds'), sensor, *safe_values])
            messagebox.showinfo('Export complete', f'Weather history saved to:\n{path}', parent=self)
        except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
            messagebox.showerror('Export failed', f'Could not export history: {type(exc).__name__}', parent=self)

    def clear_hover(self, canvas):
        canvas.delete('trend-tooltip')
        canvas._hover_point = None

    def hover_point(self, canvas, event):
        points = getattr(canvas, '_trend_points', [])
        nearest = min(points, key=lambda p: (p[0]-event.x)**2 + (p[1]-event.y)**2, default=None)
        if nearest is None or (nearest[0]-event.x)**2 + (nearest[1]-event.y)**2 > 64:
            self.clear_hover(canvas)
            return
        if nearest == getattr(canvas, '_hover_point', None):
            return
        self.clear_hover(canvas)
        canvas._hover_point = nearest
        x, y, stamp, sensor, title, value, unit = nearest
        sensor_name = 'Indoor' if sensor == 'indoor' else self.app.sensor_name(int(sensor[-1]))
        average = ' average' if self.range_var.get() != '24 hours' else ''
        text = f'{sensor_name}  ·  {title}{average}\n{datetime.fromtimestamp(stamp):%d %b %Y, %H:%M}  ·  {value:.2f}{unit}'
        item = canvas.create_text(x+12, y-12, anchor='sw', text=text, fill=TEXT,
                                  font=('Segoe UI', 10), justify='left', tags='trend-tooltip')
        left, top, right, bottom = canvas.bbox(item)
        dx = min(0, canvas.winfo_width()-right-8) + max(0, 8-left)
        dy = max(0, 8-top) + min(0, canvas.winfo_height()-bottom-8)
        canvas.move(item, dx, dy)
        left, top, right, bottom = canvas.bbox(item)
        background = canvas.create_rectangle(left-7, top-5, right+7, bottom+5,
                                             fill='#25374c', outline='#64809c', tags='trend-tooltip')
        canvas.tag_lower(background, item)

    def draw(self, canvas, sensors):
        canvas.delete('all')
        canvas._trend_points = []
        canvas._hover_point = None
        width, height = max(canvas.winfo_width(), 500), max(canvas.winfo_height(), 400)
        now = time.time()
        duration = {'24 hours': 86400, '7 days': 7*86400, '30 days': 30*86400}[self.range_var.get()]
        start = now - duration
        try:
            with closing(sqlite3.connect(HISTORY)) as db:
                rows = db.execute('SELECT recorded, sensor, temp, humidity FROM samples WHERE recorded >= ? AND recorded <= ? ORDER BY recorded', (start, now)).fetchall()
        except sqlite3.Error:
            rows = []
        rows = aggregate_history(rows, duration)
        colors = {'indoor': ACCENT, 'out1': BLUE, 'out2': ORANGE, 'out3': '#c9a9f7'}
        canvas.create_text(18, 18, anchor='nw', text='LAST ' + self.range_var.get().upper(), fill=MUTED, font=('Segoe UI', 10, 'bold'))
        for i, sensor in enumerate(sensors):
            x = 170 + i * 120
            canvas.create_oval(x, 21, x+9, 30, fill=colors.get(sensor, ACCENT), outline='')
            canvas.create_text(x+16, 17, anchor='nw', text='Indoor' if sensor == 'indoor' else self.app.sensor_name(int(sensor[-1]))[:12], fill=TEXT, font=('Segoe UI', 10))
        chart_h = max(140, (height - 85) / 2)
        for idx, (title, unit, column) in enumerate([('Temperature', '°C', 2), ('Humidity', '%', 3)]):
            top = 50 + idx * (chart_h + 18); bottom = top + chart_h - 18
            canvas.create_rectangle(0, top, width, bottom, fill=PANEL, outline='')
            canvas.create_text(18, top + 14, anchor='nw', text=title + '  ·  ' + unit, fill=TEXT, font=('Segoe UI', 12, 'bold'))
            data = [(r[0], r[1], r[column]) for r in rows if r[1] in sensors and isinstance(r[column], (int, float))]
            if not data:
                canvas.create_text(width/2, (top+bottom)/2, text='No readings collected yet', fill=MUTED, font=('Segoe UI', 11)); continue
            lo, hi = min(x[2] for x in data), max(x[2] for x in data)
            pad = max((hi-lo)*0.15, 0.4 if column == 2 else 1); lo -= pad; hi += pad
            x0, x1, y0, y1 = 65, width-28, top+48, bottom-28
            # Start with 0.2-unit grid lines, widening the step for large ranges.
            minimum_step = (hi-lo) / 40
            grid_step = next((v for v in (0.2, 0.4, 1, 2, 5, 10, 20, 50, 100, 200) if v >= minimum_step), 500)
            first = math.ceil(lo / grid_step - 1e-9)
            last = math.floor(hi / grid_step + 1e-9)
            label_stride = max(1, math.ceil(25 / ((y1-y0)*grid_step/(hi-lo))))
            for tick in range(first, last+1):
                value = tick * grid_step
                y = y1 - (value-lo)/(hi-lo)*(y1-y0)
                canvas.create_line(x0, y, x1, y, fill='#344356', dash=(2, 4))
                if tick % label_stride == 0:
                    text = f'{value:.1f}' if grid_step < 1 else f'{value:.0f}'
                    canvas.create_text(x0-8, y, anchor='e', text=text, fill=MUTED, font=('Segoe UI', 9))
            total = 24 if duration == 86400 else 7 if duration == 7*86400 else 30
            increment = 2 if duration == 86400 else 1 if duration == 7*86400 else 5
            for ago in range(total, -1, -increment):
                x = x1 - ago/total*(x1-x0)
                canvas.create_line(x, y0, x, y1, fill='#28374a', dash=(2, 4))
                anchor = 'sw' if ago == total else 'se' if ago == 0 else 's'
                canvas.create_text(x, bottom-8, anchor=anchor, text=f'-{ago}{"h" if duration == 86400 else "d"}' if ago else 'Now', fill=MUTED, font=('Segoe UI', 9))
            for sensor in sensors:
                series = [(x,y) for x,s,y in data if s == sensor]
                coords=[]
                for x,y in series:
                    coords += [x0 + max(0, (x-start)/duration)*(x1-x0), y1 - (y-lo)/(hi-lo)*(y1-y0)]
                for k in range(1, len(series)):
                    if series[k][0] - series[k-1][0] <= (900 if duration == 86400 else 5400 if duration == 7*86400 else 90000):
                        canvas.create_line(*coords[2*k-2:2*k+2], fill=colors.get(sensor, ACCENT), width=2.5)
                for k, (stamp, value) in enumerate(series):
                    x, y = coords[2*k:2*k+2]
                    canvas.create_oval(x-2, y-2, x+2, y+2, fill=colors.get(sensor,ACCENT), outline='')
                    canvas._trend_points.append((x, y, stamp, sensor, title, value, unit))
        canvas.create_text(18, height-4, anchor='sw', text='Each point is a successful local collection; Tuya values may be delayed.', fill=MUTED, font=('Segoe UI', 9))


if __name__ == '__main__':
    for subfolder in ('private', 'config', 'history'):
        (BASE / subfolder).mkdir(parents=True, exist_ok=True)
    if '--self-test' in sys.argv:
        assert setup.DEVELOPER_FILE.is_file()
        credentials = setup.load_developer()
        assert all(credentials.get(k) for k in ('access_id', 'access_secret', 'region', 'device_id'))
        assert (Path(__file__).with_name('weather-icons') / 'sun.png').is_file()
        assert (Path(__file__).with_name('battery-icons') / 'full.png').is_file()
        assert (Path(__file__).with_name('battery-icons') / 'two-bars.png').is_file()
        import tinytuya, tuya_sharing, qrcode
        from PIL import ImageTk
        app = Dashboard()
        app.update_idletasks()
        app.destroy()
    elif '--setup' in sys.argv:
        setup.App().mainloop()
    else:
        Dashboard().mainloop()
