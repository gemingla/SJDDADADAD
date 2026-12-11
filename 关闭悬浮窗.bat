@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo   正在关闭 SJDDADADAD 悬浮窗...
echo.

set FOUND=0
for /f "tokens=2 delims=," %%a in ('tasklist /fi "imagename eq pythonw.exe" /fo csv /nh 2^>nul') do (
    set "PID=%%~a"
    call :check %%a
)

if "%FOUND%"=="0" (
    echo   悬浮窗未在运行
) else (
    echo   已关闭
)

timeout /t 2 >nul
exit /b

:check
set "ONE=%~1"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + %ONE) -ErrorAction SilentlyContinue; if ($p -and $p.CommandLine -like '*overlay.py*') { Write-Host ('  关闭 PID ' + %ONE); Stop-Process -Id %ONE -Force; exit 1 } else { exit 0 }"
if errorlevel 1 set FOUND=1
exit /b
