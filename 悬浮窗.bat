@echo off
chcp 65001 >nul
cd /d "%~dp0"

set PYW=%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe
if not exist "%PYW%" set PYW=pythonw

rem 已运行就不重复开
for /f "delims=" %%i in ('powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*overlay.py*' } | Measure-Object | Select-Object -ExpandProperty Count"') do set N=%%i
if "%N%"=="1" (
    echo 悬浮窗已在运行
    timeout /t 1 >nul
    exit /b
)

start "" "%PYW%" -X utf8 overlay.py %*
exit /b
