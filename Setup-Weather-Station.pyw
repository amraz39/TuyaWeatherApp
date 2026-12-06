"""Dark Smart Life weather viewer. Login and readings use Tuya's cloud.

Saved credentials use Windows DPAPI. This uses Tuya's device-sharing SDK and
Home Assistant's public app registration for QR login.
"""
import threading
import time
import ctypes
import json
import os
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk

CLIENT = 'HA_3y9q4ak7g4ephrvke'
BG = '#101722'
FG = '#f2f6fc'
MUTED = '#b7c8dc'
PROJECT_ROOT = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
DATA_ROOT = PROJECT_ROOT / 'data'
SESSION_FILE = DATA_ROOT / 'private' / 'session.bin'
DEVELOPER_FILE = SESSION_FILE.with_name('developer.bin')


def protect(data, decrypt=False):
    """Use Windows DPAPI, bound to the current Windows user account."""
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buf = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.windll.crypt32
    kernel = ctypes.windll.kernel32
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


def save_session(session):
    encrypted = protect(json.dumps(session).encode('utf-8'))
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SESSION_FILE.with_suffix('.tmp')
    tmp.write_bytes(encrypted)
    os.replace(tmp, SESSION_FILE)


def load_session():
    return json.loads(protect(SESSION_FILE.read_bytes(), decrypt=True).decode('utf-8'))


def save_developer(data):
    DEVELOPER_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DEVELOPER_FILE.with_suffix('.tmp')
    tmp.write_bytes(protect(json.dumps(data).encode('utf-8')))
    os.replace(tmp, DEVELOPER_FILE)


def load_developer():
    return json.loads(protect(DEVELOPER_FILE.read_bytes(), decrypt=True).decode('utf-8'))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Connection setup')
        self.geometry('820x850')
        self.minsize(680, 650)
        self.configure(bg=BG)
        self.devices = []
        self.manager = None
        self.busy = False
        self.qr_image = None
        self.live_device_id = None
        self.live_values = {}
        self.developer_credentials = None
        self.last_properties = []
        self.protocol('WM_DELETE_WINDOW', self.close_app)
        self.status = tk.StringVar(value='Enter your Smart Life user code to begin.')
        self.code = tk.StringVar()
        self.selection = tk.StringVar()
        self.ip = tk.StringVar()
        self.version = tk.StringVar(value='3.3')
        tk.Label(self, text='CONNECTION SETUP', font=('Segoe UI', 10, 'bold'), bg=BG, fg='#55c6ae').pack(anchor='w', padx=26, pady=(20, 2))
        tk.Label(self, text='Connect your weather station', font=('Segoe UI', 22, 'bold'), bg=BG, fg=FG).pack(anchor='w', padx=26)
        tk.Label(self, text='Follow the steps below. Your existing Smart Life setup stays in place.', font=('Segoe UI', 10), bg=BG, fg=MUTED).pack(anchor='w', padx=26, pady=(2, 12))

        status_panel = tk.Frame(self, bg='#243447', padx=14, pady=10)
        status_panel.pack(fill='x', padx=26, pady=(0, 10))
        tk.Label(status_panel, text='STATUS', bg='#243447', fg='#55c6ae', font=('Segoe UI', 9, 'bold')).pack(anchor='w')
        tk.Label(status_panel, textvariable=self.status, bg='#243447', fg=FG, font=('Segoe UI', 10), wraplength=700, justify='left', anchor='w').pack(fill='x', pady=(3, 0))

        tabs = ttk.Notebook(self)
        tabs.pack(fill='x', padx=26)
        connect = tk.Frame(tabs, bg=BG, padx=14, pady=10)
        tools = tk.Frame(tabs, bg=BG, padx=14, pady=10)
        tabs.add(connect, text='  Connect  ')
        tabs.add(tools, text='  Advanced tools  ')

        tk.Label(connect, text='1   Sign in to Smart Life', bg=BG, fg=FG, font=('Segoe UI', 12, 'bold')).pack(anchor='w')
        tk.Label(connect, text='Find your User Code in Smart Life → Me → Settings → Account and Security.', bg=BG, fg=MUTED, font=('Segoe UI', 9), wraplength=690, justify='left').pack(anchor='w', pady=(2, 5))
        row = tk.Frame(connect, bg=BG); row.pack(fill='x')
        tk.Entry(row, textvariable=self.code, show='•', font=('Segoe UI', 11), bg='#27374b', fg=FG, insertbackground=FG, relief='flat').pack(side='left', fill='x', expand=True, ipady=6)
        self.login_button = tk.Button(row, text='Show login QR', command=self.login, bg='#55c6ae', fg='#0d2021', font=('Segoe UI', 10, 'bold'), relief='flat', padx=14, pady=5)
        self.login_button.pack(side='left', padx=(10, 0))
        self.qr = tk.Label(connect, bg=BG)
        self.qr.pack()
        tk.Label(connect, text='2   Choose your station', bg=BG, fg=FG, font=('Segoe UI', 12, 'bold')).pack(anchor='w', pady=(8, 2))
        tk.Label(connect, text='After signing in, select your weather station from the list.', bg=BG, fg=MUTED, font=('Segoe UI', 9)).pack(anchor='w', pady=(0, 5))
        self.choose = ttk.Combobox(connect, textvariable=self.selection, state='readonly', font=('Segoe UI', 11))
        self.choose.pack(fill='x', pady=(0, 6))
        self.choose.bind('<<ComboboxSelected>>', lambda event: self.show_device())
        tk.Label(connect, text='3   Connect your Tuya project', bg=BG, fg=FG, font=('Segoe UI', 12, 'bold')).pack(anchor='w')
        tk.Label(connect, text='Enter your project credentials, then read the station properties.\nSuccessful credentials are encrypted and saved for this Windows user.', bg=BG, fg=MUTED, font=('Segoe UI', 9), justify='left').pack(anchor='w', pady=(2, 5))
        tk.Button(connect, text='Enter project credentials  →', command=self.developer_dialog, bg='#55c6ae', fg='#0d2021', font=('Segoe UI', 10, 'bold'), relief='flat', padx=14, pady=6).pack(anchor='w')

        tk.Label(tools, text='Diagnostics', bg=BG, fg=FG, font=('Segoe UI', 12, 'bold')).pack(anchor='w')
        tk.Label(tools, text='Optional tools for checking a connection or inspecting station data.', bg=BG, fg=MUTED, font=('Segoe UI', 9)).pack(anchor='w', pady=(2, 8))
        cloud = tk.Frame(tools, bg=BG); cloud.pack(fill='x', pady=3)
        for text, command in [('Refresh readings', self.refresh), ('Find cloud readings', self.extra_cloud), ('Product details', self.show_product)]:
            tk.Button(cloud, text=text, command=command, bg='#344a62', fg=FG, relief='flat', padx=9, pady=6).pack(side='left', padx=(0, 6))
        cloud2 = tk.Frame(tools, bg=BG); cloud2.pack(fill='x', pady=3)
        for text, command in [('Listen for cloud updates', self.listen_live), ('Show raw properties', self.show_raw), ('Forget Smart Life session', self.forget)]:
            tk.Button(cloud2, text=text, command=command, bg='#344a62', fg=FG, relief='flat', padx=9, pady=6).pack(side='left', padx=(0, 6))
        tk.Label(tools, text='Local network / WireGuard', bg=BG, fg=FG, font=('Segoe UI', 10, 'bold')).pack(anchor='w', pady=(9, 3))
        local = tk.Frame(tools, bg=BG); local.pack(fill='x')
        tk.Label(local, text='Station IP', bg=BG, fg=MUTED).pack(side='left')
        tk.Entry(local, textvariable=self.ip, width=17, bg='#27374b', fg=FG, insertbackground=FG).pack(side='left', padx=6)
        tk.Label(local, text='Protocol', bg=BG, fg=MUTED).pack(side='left')
        ttk.Combobox(local, textvariable=self.version, state='readonly', values=('3.1', '3.2', '3.3', '3.4', '3.5'), width=5).pack(side='left', padx=4)
        tk.Button(local, text='Test local readings', command=self.local_read, bg='#344a62', fg=FG, relief='flat', padx=9, pady=5).pack(side='left', padx=6)
        tk.Button(tools, text='Ask station for DP 101–104', command=lambda: self.local_read(targeted=True), bg='#344a62', fg=FG, relief='flat', padx=9, pady=5).pack(anchor='w', pady=(6, 0))

        tk.Label(self, text='RESULTS', bg=BG, fg=MUTED, font=('Segoe UI', 9, 'bold')).pack(anchor='w', padx=26, pady=(12, 4))
        self.readings = tk.Text(self, bg='#1a2838', fg=FG, font=('Segoe UI', 11), relief='flat', wrap='word', padx=16, pady=12, state='disabled')
        self.readings.pack(fill='both', expand=True, padx=26, pady=(0, 20))
        if DEVELOPER_FILE.exists():
            self.after(100, self.restore_developer)
        elif SESSION_FILE.exists():
            self.after(100, self.restore_login)

    def ui(self, fn, *args):
        self.after(0, lambda: fn(*args))

    def worker(self, fn):
        if self.busy:
            self.status.set('A request is already in progress. Please wait.')
            return
        self.busy = True
        self.login_button.configure(state='disabled')
        def run():
            try:
                fn()
            except Exception as exc:
                # Do not log full responses: they may contain credentials.
                self.ui(self.status.set, 'Connection failed (' + type(exc).__name__ + '). Check your connection and user code, then try again.')
            finally:
                self.busy = False
                self.ui(lambda: self.login_button.configure(state='normal'))
        threading.Thread(target=run, daemon=True).start()

    def login(self):
        code = self.code.get().strip()
        if not code:
            self.status.set('Enter your Smart Life user code first.')
            return
        self.status.set('Contacting Tuya to create a login QR code…')
        self.worker(lambda: self.login_worker(code))

    def login_worker(self, code):
        from tuya_sharing import LoginControl, Manager
        import qrcode
        from PIL import ImageTk
        # Keep request failures visible and avoid the SDK's long default wait.
        import tuya_sharing.user as tuya_user
        tuya_user.DEFAULT_TIMEOUT = 15
        response = LoginControl().qr_code(CLIENT, 'haauthorize', code)
        if not response.get('success'):
            error_code = str(response.get('code', 'unknown'))
            self.ui(self.status.set, 'Tuya rejected the login request (code ' + error_code + '). Check the user code and try again.')
            return
        token = response['result']['qrcode']
        image = qrcode.make('smartlife--qrLogin?token=' + token).resize((220, 220))
        def show_qr():
            self.qr_image = ImageTk.PhotoImage(image)
            self.qr.configure(image=self.qr_image)
            self.status.set('In Smart Life, tap + → Scan, scan this code, and confirm the login.')
        self.ui(show_qr)
        info = None
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            try:
                ok, result = LoginControl().login_result(token, CLIENT, code)
                if ok:
                    info = result
                    break
            except Exception:
                pass
            time.sleep(2)
        if not info:
            self.ui(self.status.set, 'Login timed out. Generate a new QR code and try again.')
            return
        session = {'user_code': code, 'terminal_id': info.get('terminal_id'), 'endpoint': info.get('endpoint') or info.get('end_point'), 'token_info': {k: info.get(k) for k in ('t', 'uid', 'expire_time', 'access_token', 'refresh_token')}}
        save_session(session)
        self.make_manager(session)
        self.ui(lambda: self.qr.configure(image=''))
        self.ui(self.code.set, '')
        self.fetch_devices()

    def make_manager(self, session):
        from tuya_sharing import Manager
        class InMemoryTokens:
            def update_token(self, updated):
                session['token_info'].update(updated)
                save_session(session)
        self.manager = Manager(CLIENT, session['user_code'], session['terminal_id'], session['endpoint'], session['token_info'], InMemoryTokens())

    def restore_login(self):
        self.status.set('Restoring your saved login and contacting Tuya…')
        def run():
            try:
                self.make_manager(load_session())
                self.fetch_devices()
            except Exception:
                self.manager = None
                self.ui(self.status.set, 'Saved login could not be restored. Enter your user code and scan a new QR code.')
        self.worker(run)

    def fetch_devices(self):
        devices = []
        homes = self.manager.home_repository.query_homes()
        self.manager.user_homes = homes
        for home in homes:
            devices.extend(self.manager.device_repository.query_devices_by_home(home.id))
        unique = {d.id: d for d in devices}
        self.devices = list(unique.values())
        self.ui(self.present_devices)

    def present_devices(self):
        names = [str(getattr(d, 'name', 'Device')) + '  [' + str(d.id)[-6:] + ']' for d in self.devices]
        self.choose['values'] = names
        if not names:
            self.status.set('No devices returned by Tuya. Check the Smart Life account used for login.')
            return
        matches = [i for i, d in enumerate(self.devices) if any(w in str(getattr(d, 'name', '')).lower() for w in ('weather', 'station'))]
        self.choose.current(matches[0] if matches else 0)
        self.show_device()

    def show_device(self):
        i = self.choose.current()
        if i < 0 or i >= len(self.devices):
            return
        d = self.devices[i]
        values = getattr(d, 'status', None)
        lines = []
        if isinstance(values, dict):
            lines = [str(k).replace('_', ' ').title() + ':  ' + str(v) for k, v in values.items()]
        elif isinstance(values, list):
            for value in values:
                if isinstance(value, dict):
                    lines.append(str(value.get('code', 'Value')).replace('_', ' ').title() + ':  ' + str(value.get('value', '—')))
        text = '\n\n'.join(lines) if lines else 'No readings were returned for this device. Try Refresh readings or select another device.'
        self.readings.configure(state='normal')
        self.readings.delete('1.0', 'end')
        self.readings.insert('1.0', text)
        self.readings.configure(state='disabled')
        self.status.set('Cloud values from Tuya. Raw numbers may need scaling or units; compare with Smart Life.')

    def refresh(self):
        if self.developer_credentials:
            self.query_developer(self.developer_credentials)
            return
        if not self.manager:
            self.status.set('Log in first.')
            return
        old = self.choose.current()
        old_id = self.devices[old].id if 0 <= old < len(self.devices) else None
        self.status.set('Refreshing from Tuya cloud…')
        def run():
            self.fetch_devices()
            def restore():
                for i, device in enumerate(self.devices):
                    if device.id == old_id:
                        self.choose.current(i)
                        self.show_device()
                        break
            self.ui(restore)
        self.worker(run)

    def developer_dialog(self):
        i = self.choose.current()
        if i < 0 or i >= len(self.devices):
            self.status.set('Select your weather station first.')
            return
        try:
            import tinytuya
        except ImportError:
            self.status.set('Developer cloud needs TinyTuya: python -m pip install tinytuya')
            return
        dialog = tk.Toplevel(self)
        dialog.title('Tuya developer cloud')
        dialog.configure(bg=BG)
        dialog.geometry('560x360')
        tk.Label(dialog, text='Developer project credentials', bg=BG, fg=FG, font=('Segoe UI', 14, 'bold')).pack(anchor='w', padx=20, pady=12)
        tk.Label(dialog, text='Credentials are encrypted and saved for this Windows user.\nRequests are sent to Tuya cloud.', bg=BG, fg=MUTED, justify='left').pack(anchor='w', padx=20)
        frame = tk.Frame(dialog, bg=BG)
        frame.pack(fill='x', padx=20, pady=12)
        try:
            saved = load_developer() if DEVELOPER_FILE.exists() else {}
        except Exception:
            saved = {}
        access = tk.StringVar(value=saved.get('access_id', ''))
        secret = tk.StringVar(value=saved.get('access_secret', ''))
        region = tk.StringVar(value=saved.get('region', 'eu'))
        for label, variable, mask in [('Access ID', access, ''), ('Access Secret', secret, '•')]:
            line = tk.Frame(frame, bg=BG)
            line.pack(fill='x', pady=4)
            tk.Label(line, text=label, width=14, anchor='w', bg=BG, fg=FG).pack(side='left')
            tk.Entry(line, textvariable=variable, show=mask, bg='#27374b', fg=FG, insertbackground=FG).pack(side='left', fill='x', expand=True, ipady=3)
        line = tk.Frame(frame, bg=BG)
        line.pack(fill='x', pady=4)
        tk.Label(line, text='Data center', width=14, anchor='w', bg=BG, fg=FG).pack(side='left')
        ttk.Combobox(line, textvariable=region, state='readonly', values=('eu', 'eu-w', 'us', 'us-e', 'cn', 'in', 'sg'), width=10).pack(side='left')
        dialog_status = tk.StringVar(value='Enter your Access ID and Access Secret to continue.')
        tk.Label(dialog, textvariable=dialog_status, bg=BG, fg='#ffe19b', font=('Segoe UI', 9), wraplength=500, justify='left').pack(anchor='w', padx=20, pady=(0, 6))
        def submit():
            api_id, api_secret, api_region = access.get().strip(), secret.get().strip(), region.get()
            if not api_id or not api_secret:
                dialog_status.set('Both the Access ID and Access Secret are required.')
                return
            device_id = str(self.devices[i].id)
            settings = {'access_id': api_id, 'access_secret': api_secret, 'region': api_region, 'device_id': device_id}
            dialog.destroy()
            self.query_developer(settings, save_on_success=True)
        tk.Button(dialog, text='Read properties', command=submit, bg='#55c6ae', fg='#0d2021', relief='flat', padx=15, pady=6).pack(anchor='w', padx=20)

    def restore_developer(self):
        try:
            self.query_developer(load_developer())
        except Exception:
            self.status.set('Could not read the saved developer login. Check Windows permissions.')

    def query_developer(self, settings, save_on_success=False):
        self.status.set('Connecting to Tuya cloud for weather readings…')
        def run():
            import tinytuya
            from urllib.parse import quote
            cloud = tinytuya.Cloud(apiRegion=settings['region'], apiKey=settings['access_id'], apiSecret=settings['access_secret'])
            result = cloud.cloudrequest('/v2.0/cloud/thing/' + quote(settings['device_id'], safe='') + '/shadow/properties')
            if not isinstance(result, dict) or not result.get('success'):
                code = result.get('code', result.get('Err', 'unknown')) if isinstance(result, dict) else 'unknown'
                safe_code = str(code)
                if not safe_code.lstrip('-').isdigit():
                    safe_code = 'unknown'
                self.ui(self.status.set, 'Tuya cloud request failed (code ' + safe_code + '). Check project region, API subscription and internet.')
                return
            self.developer_credentials = settings
            if save_on_success:
                try:
                    save_developer(settings)
                except Exception:
                    self.ui(self.show_extra, result)
                    self.ui(self.status.set, 'Readings received, but the developer login could not be saved.')
                    return
            self.ui(self.show_extra, result)
        self.worker(run)

    def show_product(self):
        i = self.choose.current()
        if i < 0 or i >= len(self.devices):
            self.status.set('Select the weather station first.')
            return
        d = self.devices[i]
        fields = [('Product name', 'product_name'), ('Product ID', 'product_id'), ('Category', 'category'), ('Model', 'model')]
        lines = [label + ': ' + str(getattr(d, key, None) or 'not supplied') for label, key in fields]
        self.readings.configure(state='normal')
        self.readings.delete('1.0', 'end')
        self.readings.insert('1.0', '\n\n'.join(lines))
        self.readings.configure(state='disabled')
        self.status.set('Product details only. Device IDs, local keys, and login tokens are not shown.')

    def extra_cloud(self):
        i = self.choose.current()
        if not self.manager or i < 0 or i >= len(self.devices):
            self.status.set('Log in and select your station first.')
            return
        from urllib.parse import quote
        device_id = quote(str(self.devices[i].id), safe='')
        self.status.set('Asking Tuya for additional cloud properties…')
        def run():
            try:
                result = self.manager.customer_api.get('/v2.0/cloud/thing/' + device_id + '/shadow/properties')
            except Exception as exc:
                self.ui(self.show_extra_error, type(exc).__name__)
                return
            self.ui(self.show_extra, result)
        self.worker(run)

    def show_extra_error(self, kind):
        self.status.set('Additional cloud properties unavailable (' + kind + '). The QR login may not support this API.')

    def show_extra(self, response):
        body = response.get('result', {}) if isinstance(response, dict) else {}
        props = body.get('properties', []) if isinstance(body, dict) else []
        if not isinstance(props, list) or not props:
            self.status.set('Tuya returned no additional cloud properties for this login.')
            return
        self.last_properties = props
        values = {str(item.get('code', '')).lower(): item.get('value') for item in props if isinstance(item, dict)}
        def display(code, unit):
            value = values.get(code)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return '—'
            return f'{value / 10:g} {unit}'
        comfort = str(values.get('com') or 'not available').replace('_', ' ').capitalize()
        self.readings.configure(state='normal')
        self.readings.delete('1.0', 'end')
        self.readings.tag_configure('section', font=('Segoe UI', 12, 'bold'), foreground='#7ad6c4', spacing3=8)
        self.readings.tag_configure('big', font=('Segoe UI', 21, 'bold'), foreground='#f2f6fc', spacing3=8)
        self.readings.tag_configure('small', font=('Segoe UI', 11), foreground='#b7c8dc', spacing3=10)
        self.readings.insert('end', 'INSIDE\n', 'section')
        self.readings.insert('end', display('intemp', '°C') + '    ' + display('inhum', '%') + '\n', 'big')
        self.readings.insert('end', 'Temperature                         Humidity\n\n', 'small')
        self.readings.insert('end', 'OUTSIDE  ·  SENSOR 1\n', 'section')
        self.readings.insert('end', display('ch1temp', '°C') + '    ' + display('ch1hum', '%') + '\n', 'big')
        self.readings.insert('end', 'Temperature                         Humidity\n\n', 'small')
        self.readings.insert('end', 'COMFORT\n', 'section')
        self.readings.insert('end', comfort + '\n', 'small')
        self.readings.insert('end', 'Additional sensor channels and encoded settings are available under Show all raw properties.\nThe five-day forecast is not included in this response.', 'small')
        self.readings.configure(state='disabled')
        self.status.set('Updated from Tuya cloud at ' + time.strftime('%H:%M:%S') + '. Press Refresh readings for the latest values.')

    def show_raw(self):
        props = self.last_properties
        if not props:
            self.status.set('No full property response yet. Refresh using the developer cloud first.')
            return
        lines = []
        for prop in props:
            if not isinstance(prop, dict):
                continue
            name = prop.get('code', 'unknown')
            value = prop.get('value', '—')
            dp = prop.get('dp_id', prop.get('dpId', '?'))
            lines.append(str(name) + ' (DP ' + str(dp) + '):  ' + str(value))
        self.readings.configure(state='normal')
        self.readings.delete('1.0', 'end')
        self.readings.insert('1.0', '\n\n'.join(lines) if lines else 'No readable properties returned.')
        self.readings.configure(state='disabled')
        self.status.set('Raw data from Tuya. Empty sensor channels can contain placeholder values.')

    def listen_live(self):
        i = self.choose.current()
        if not self.manager or i < 0 or i >= len(self.devices):
            self.status.set('Log in and select the station first.')
            return
        device = self.devices[i]
        manager = self.manager
        self.live_device_id = str(device.id)
        self.live_values = {}
        self.status.set('Starting Tuya cloud live listener. Readings appear when the station reports; this may take several minutes.')
        def listen():
            device.set_up = True
            manager.device_map = {device.id: device}
            manager.refresh_mq()
            manager.mq.add_message_listener(self.on_live_message)
            self.ui(self.check_live_connection, manager, time.monotonic())
        self.worker(listen)

    def check_live_connection(self, manager, started):
        if self.manager is not manager or not self.live_device_id or not manager.mq:
            return
        client = manager.mq.client
        connected = bool(client and client.is_connected())
        if not self.live_values:
            if connected:
                self.status.set('Connected to Tuya live service. Waiting for a report from this station; readings may take several minutes.')
            elif time.monotonic() - started > 20:
                self.status.set('Tuya live service is not connected yet. Check internet, VPN and firewall; the app will keep trying.')
            else:
                self.status.set('Connecting to Tuya live service…')
        self.after(5000, lambda: self.check_live_connection(manager, started))

    def on_live_message(self, message):
        if not isinstance(message, dict) or message.get('protocol') != 4:
            return
        data = message.get('data') or {}
        if str(data.get('devId')) != self.live_device_id:
            return
        updates = []
        for item in data.get('status') or []:
            if not isinstance(item, dict):
                continue
            dp = item.get('dpId', item.get('code'))
            value = item.get('value')
            if isinstance(dp, (int, str)) and isinstance(value, (int, float, bool, str)):
                updates.append((dp, value))
        if updates:
            self.ui(self.show_live, updates)

    def show_live(self, updates):
        for dp, value in updates:
            self.live_values[dp] = value
        self.readings.configure(state='normal')
        self.readings.delete('1.0', 'end')
        self.readings.insert('1.0', '\n\n'.join('DP ' + str(dp) + ':  ' + str(value) for dp, value in sorted(self.live_values.items(), key=lambda entry: str(entry[0]))))
        self.readings.configure(state='disabled')
        self.status.set('Live cloud report received. Values are raw; compare with Smart Life before applying units or scaling.')

    def close_app(self):
        self.live_device_id = None
        if self.manager and self.manager.mq:
            self.manager.mq.stop()
        self.destroy()

    def local_read(self, targeted=False):
        i = self.choose.current()
        if i < 0 or i >= len(self.devices):
            self.status.set('Select your station first.')
            return
        try:
            import tinytuya
        except ImportError:
            self.status.set('Local testing needs TinyTuya. Run: python -m pip install tinytuya')
            return
        device = self.devices[i]
        key = getattr(device, 'local_key', None)
        if not key:
            self.status.set('Tuya did not provide a local key for this device.')
            return
        address, version = self.ip.get().strip(), self.version.get()
        import ipaddress
        try:
            ipaddress.ip_address(address)
            ver = float(version)
        except ValueError:
            self.status.set('Enter a valid station IP and protocol version.')
            return
        self.status.set('Connecting to the station over the network. Make sure WireGuard is connected…')
        def run():
            local = tinytuya.Device(str(device.id), address, key, dev_type='device22' if targeted else 'default', version=ver, connection_timeout=5, connection_retry_limit=1)
            if targeted:
                local.set_dpsUsed({str(dp): None for dp in (1, 101, 102, 103, 104)})
            result = local.status()
            self.ui(self.show_local, result)
        self.worker(run)

    def show_local(self, result):
        self.readings.configure(state='normal')
        self.readings.delete('1.0', 'end')
        if not isinstance(result, dict) or 'Error' in result:
            code = str(result.get('Err', 'unknown')) if isinstance(result, dict) else 'no response'
            if not (code.isdigit() or code in ('unknown', 'no response')):
                code = 'unknown'
            self.readings.insert('1.0', 'Local request failed. TinyTuya error code: ' + code + '\n\nThe requested data-point format may be unsupported, or the connection, protocol version or key may be incorrect. No data has been changed.')
            self.status.set('Local connection did not return readings.')
        else:
            values = result.get('dps', {})
            lines = ['DP ' + str(k) + ':  ' + str(v) for k, v in values.items()]
            self.readings.insert('1.0', '\n\n'.join(lines) if lines else 'No local data points were returned.')
            self.status.set('Local values are raw. Compare DP 101–104 with Smart Life before applying any scale.')
        self.readings.configure(state='disabled')

    def forget(self):
        if self.busy:
            self.status.set('Please wait for the current request to finish before clearing the session.')
            return
        self.live_device_id = None
        if self.manager and self.manager.mq:
            self.manager.mq.stop()
        self.manager = None
        self.devices = []
        self.developer_credentials = None
        self.last_properties = []
        try:
            SESSION_FILE.unlink(missing_ok=True)
            DEVELOPER_FILE.unlink(missing_ok=True)
        except OSError:
            self.status.set('Could not delete the saved session file. Check Windows file permissions.')
            return
        self.choose.set('')
        self.choose['values'] = []
        self.qr.configure(image='')
        self.readings.configure(state='normal')
        self.readings.delete('1.0', 'end')
        self.readings.configure(state='disabled')
        self.status.set('Saved session deleted from this computer. Close the app to clear remaining memory.')


if __name__ == '__main__':
    App().mainloop()
