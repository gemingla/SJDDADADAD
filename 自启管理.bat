@echo off
chcp 65001 >nul
cd /d "%~dp0"
title SJDDADADAD - 开机自启管理

:menu
cls
echo.
echo   ╔══════════════════════════════════════════╗
echo   ║   SJDDADADAD · 开机自启管理                ║
echo   ╚══════════════════════════════════════════╝
echo.
python -X utf8 autostart.py status 2>nul
echo.
echo   ────────────────────────────────────────────
echo    [1] 安装开机自启
echo    [2] 移除开机自启
echo    [3] 立即测试一次（模拟开机）
echo    [4] 打开网页
echo    [0] 退出
echo   ────────────────────────────────────────────
echo.
set /p choice=  请选择：

if "%choice%"=="1" ( python -X utf8 autostart.py install & pause & goto menu )
if "%choice%"=="2" ( python -X utf8 autostart.py uninstall & pause & goto menu )
if "%choice%"=="3" ( python -X utf8 autostart.py test & pause & goto menu )
if "%choice%"=="4" ( start "" http://127.0.0.1:8770 & goto menu )
if "%choice%"=="0" exit /b
goto menu
