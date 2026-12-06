# Weather Station Dashboard

A private Windows desktop dashboard for a Tuya / Smart Life weather station. It displays indoor and outdoor temperature and humidity in a readable dark interface, records local trends, and shows an optional five-day forecast.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue) ![Platform](https://img.shields.io/badge/Platform-Windows-4b9fea) ![Version](https://img.shields.io/badge/Version-1.4.2-62bea3)

## Features

- Indoor conditions, the selected outdoor sensor, and reported comfort.
- Up to three selectable outdoor sensor channels; unconnected channels can contain placeholder values.
- Indoor and outdoor trend charts for 24 hours, seven days, or 30 days, with CSV export.
- Local history recorded while the app runs, normally every five minutes.
- Five-day forecast and place search from Open-Meteo, with local weather icons.
- Experimental battery indicators for the main unit and selected outdoor sensor.
- Windows-protected Tuya credentials and a read-only cloud-property request.

&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;<img src="weather_station.jpg" alt="Weather station" width="400">

## Start on Windows

Place the project in a folder your Windows user can write to, such as Documents. If a built **WeatherStation.exe** is present, double-click it; it does not require Python. Otherwise install Python 3.11 or later with Tkinter, then double-click **Start-Weather-Station.bat**. The batch launcher installs missing packages from `requirements.txt` into the Python environment selected by `python`; make sure that command selects Python 3.11 or later.

The app creates `data/private`, `data/config`, and `data/history` inside its own folder on startup. A new clone does not contain credentials because `data/` is excluded from Git. Follow the setup below once per Windows account/computer.

## First-time Tuya setup

1. Pair the weather station with the **Smart Life** or **Tuya Smart** phone app and confirm its readings appear there. If it is already paired, leave it paired; there is no need to reset it.
2. Register or sign in at the [Tuya IoT Developer Platform](https://iot.tuya.com/). Under **Cloud**, create a cloud project. Choose **Smart Home** as the development method and select the data center that corresponds to the country used to register the phone app account. See [Tuya's regional mapping](https://github.com/tuya/tuya-home-assistant/blob/main/docs/regions_dataCenters.md).
3. Authorize the project services needed for device access: **IoT Core**, **Authorization Token Management**, and **Smart Home Basic Service**, if offered. Review the current trial, quota, renewal and pricing terms before accepting. Tuya may change its portal and plans.
4. In the project's **Devices** tab, choose **Link Tuya App Account** / **Link App Account** and add the existing phone-app account. Scan the linking QR code with Smart Life's scanner and confirm. Check that the weather station appears in the device list.
5. Launch the dashboard and click **Open connection setup**. Find the Smart Life **User Code** on the phone under **Me → Settings → Account and Security → User Code**. Enter it in setup, click **Show login QR**, scan with Smart Life (**+ → Scan**), and confirm. The confirmation may identify Home Assistant because the app uses its public Tuya device-sharing registration.
6. Select the weather station in the setup window. Click **Enter project credentials** and enter the project's **Access ID / Client ID** and **Access Secret / Client Secret** from the developer project's Overview. Choose the correct region; `eu` means Central Europe. Click **Read properties**. Follow the status message above the setup steps. The app saves the credentials only after a successful response. Optional troubleshooting controls are grouped under **Advanced tools**.
7. Return to the dashboard window and click **Refresh**. Use **Forecast location** to select a location, and **Settings** to choose connected outdoor sensors.

Do not post the Access Secret, User Code, local key, QR code, or saved credential files. The app encrypts saved login and developer credentials with Windows DPAPI for the current Windows user; weather history and location preferences are stored locally without encryption. Later starts reuse the saved developer credentials and do not require the developer website or another QR scan. If the account, device, project, or permissions change, setup may need to be repeated.

The Tuya developer project and its API permissions must remain active. The website does not need to be open. The app needs internet access to fetch cloud data. A VPN that blocks internet access may prevent updates.

## Build the executable

From PowerShell in this project folder, install the runtime dependencies and PyInstaller, then build:

```powershell
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name WeatherStation --icon weather.ico `
  --add-data "Setup-Weather-Station.pyw;." `
  --add-data "weather-icons;weather-icons" `
  --add-data "battery-icons;battery-icons" `
  --collect-all charset_normalizer `
  --hidden-import tuya_sharing --hidden-import tinytuya `
  --hidden-import qrcode --hidden-import qrcode.image.pil `
  --hidden-import PIL.ImageTk --hidden-import PIL._tkinter_finder `
  --exclude-module IPython --exclude-module matplotlib --exclude-module numpy `
  --exclude-module pandas --exclude-module scipy `
  --workpath build --specpath . --distpath . Weather-Station.pyw
```

This creates `WeatherStation.exe` in the project folder, next to `data/`. The one-file executable bundles the setup screen and icons, but **does not bundle credentials or history**; keep the executable beside the `data` folder. Build on Windows for Windows. The `.exe`, build output and local data are ignored by Git; `WeatherStation.spec` is included for repeatable builds.

## Use the dashboard

**Refresh** requests the latest station properties and, when a forecast location is set, immediately requests a fresh Open-Meteo forecast. Automatic forecast requests normally run every 30 minutes. Station data is marked stale after 15 minutes without a successful update; the forecast is marked potentially outdated after 90 minutes or a failed update. The last successful forecast is cached locally and remains visible if a later request fails or after restarting offline. Its age is shown; the cached forecast is not live.

The **Trends** window offers 24-hour individual readings, seven-day hourly averages, and 30-day daily averages. Hover over a point to see its sensor, local collection time, and value (longer views show the start of the averaging period). The graph starts when data is first collected and does not import historical Smart Life data. Missing periods are not interpolated. **Export all history to CSV** saves the original recorded samples, local timestamps with UTC offsets, sensor identifiers, temperature in °C, and humidity in percent. Exports are unencrypted; choose a private location and handle them accordingly. Sampling time is the computer's local collection time; Tuya's values can be delayed.

Use **Settings** to choose which outdoor sensors are connected and optionally give each one a name. Sensor 1 is enabled by default. **View station data** displays other properties as raw values; encoded settings are not interpreted. Forecast **Day** is the highest hourly temperature between sunrise and sunset; **Night** is the lowest hourly temperature from that sunset until the following sunrise. If the necessary forecast data is missing, the app shows a dash. Forecast humidity is the average of hourly relative-humidity estimates for the calendar day and is omitted when fewer than 18 valid hours are available.

Battery indications are experimental. A reported value of 4 coincided with four full bars for both the main unit and sensor 1 in one observation, so it is shown as a full icon. The mapping is not verified and other states use an unknown icon. The main-unit label “On battery or mains” indicates that either power source is possible; the app cannot determine which is in use, including when fewer bars are reported. Check Smart Life for authoritative status.

The forecast comes from Open-Meteo, not the station, and may differ from Smart Life. City searches and forecast coordinates are sent to Open-Meteo. If an already-saved coordinate lacks a place name, a one-time reverse lookup sends it to OpenStreetMap Nominatim and caches the result locally. Open-Meteo's free service is intended for non-commercial use and is subject to its terms and limits.

## Project layout

```text
WeatherStation/
├── Weather-Station.pyw           Dashboard and trend charts
├── Setup-Weather-Station.pyw     Smart Life and developer-project setup
├── Start-Weather-Station.bat     Windows launcher for Python source
├── WeatherStation.exe            Optional locally built executable (Git-ignored)
├── weather.ico                   Executable icon
├── requirements.txt              Python package requirements
├── weather-icons/                Bundled local forecast icons
├── battery-icons/                Bundled local battery icons
├── data/                         Private local data; excluded from Git
│   ├── private/                  DPAPI-encrypted credentials and sessions
│   ├── config/                   Location and sensor preferences
│   └── history/                  Local SQLite measurement history
├── .gitignore
└── README.md
```

`data/private/session.bin` contains a saved Smart Life login, and `data/private/developer.bin` contains the developer project credentials and selected device ID. Windows DPAPI binds these encrypted files to the Windows user account; a copy generally cannot be decrypted by another user or on another computer. Set up credentials again if needed on a different computer. The history database and preferences are **not encrypted** and can reveal sensor readings or location.

## Privacy and GitHub

The `.gitignore` excludes the entire `data/` directory, Python caches, common Tuya credential files, CSV exports, and logs. **Never commit or publish `data/`, credentials, device IDs, location preferences, or diagnostic logs.** `.gitignore` only prevents untracked files from being added normally: it does not remove files already tracked, and forced additions can override it. Uploading files directly on GitHub or sharing an archive can bypass these rules. Review `git status` and the staged diff before committing, and do not remove the ignore rule.

If migrating from an older version that stored data in `%LOCALAPPDATA%\WeatherStationViewer`, any copied files are separate and will not be synchronized. The packaged app reads and writes its project-local `data/` folder. In dashboard settings, **Forget saved connection** deletes the project's saved credentials but retains history and does not revoke the Tuya-side authorization.

The app does not intentionally add telemetry. It is not a network sandbox. Tuya, Open-Meteo, OpenStreetMap, Python dependencies, and Windows have not been independently audited. Review the source and dependencies before use.

Security maintenance requires keeping Windows, Python, OpenSSL and dependencies updated and rebuilding the executable. A package vulnerability scan does not audit Python itself or prove the application secure. The current locally built executable uses the installed Python 3.11.4 and its OpenSSL 1.1.1u runtime; these are outdated. Rebuild with a current supported Python release and its current OpenSSL before relying on this build for production use. Exported CSV, preferences, forecast cache and history are not encrypted.

## Dependencies and attribution

- [Tuya Device Sharing SDK](https://github.com/tuya/tuya-device-sharing-sdk) and [TinyTuya](https://github.com/jasonacox/tinytuya) for Tuya connection and cloud requests.
- [Pillow](https://python-pillow.org/) and [python-qrcode](https://github.com/lincolnloop/python-qrcode) for graphics and QR setup.
- Forecast data: [Open-Meteo](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Geocoding uses GeoNames via Open-Meteo.
- Reverse geocoding: [Nominatim](https://nominatim.org/), © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
- Forecast icons are bundled with the project in `weather-icons/`.

See the individual dependencies and providers for their licenses, policies, and usage limits.