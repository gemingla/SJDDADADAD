@echo off
chcp 65001 >nul
cd /d "%~dp0"

set PYW=%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe
if not exist "%PYW%" set PYW=pythonw

rem 已在跑就不重复开
powershell -NoProfile -Command ^
  "if (Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*desk.py*' }) { exit 1 } else { exit 0 }"
if errorlevel 1 (
    echo 桌面程序已在运行
    timeout /t 1 >nul
    exit /b
)

start "" "%PYW%" -X utf8 desk.py
exit /b
