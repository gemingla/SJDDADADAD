@echo off
chcp 65001 >nul
cd /d "%~dp0"
title SJDDADADAD - e听说答案
echo.
echo   SJDDADADAD 正在启动...
echo.
start "" http://127.0.0.1:8770
python -X utf8 app.py
echo.
echo   服务已停止
pause
