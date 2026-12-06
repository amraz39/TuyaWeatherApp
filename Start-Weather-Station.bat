@echo off
cd /d "%~dp0"
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
  echo Python 3.11 or newer must be selected by the python command. You can also use WeatherStation.exe.
  pause
  exit /b 1
)
python -c "import tuya_sharing, qrcode, PIL, tinytuya, requests, urllib3; assert tuple(map(int, PIL.__version__.split('.')[:2])) >= (13, 0); assert tuple(map(int, requests.__version__.split('.')[:3])) >= (2, 32, 4); assert tuple(map(int, urllib3.__version__.split('.')[:2])) >= (2, 5)" >nul 2>&1
if errorlevel 1 (
  echo Installing Tuya SDK, TinyTuya, qrcode and Pillow from Python's package repository...
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Installation failed. Check Python and your internet connection.
    pause
    exit /b 1
  )
)
start "" pythonw "%~dp0Weather-Station.pyw"
