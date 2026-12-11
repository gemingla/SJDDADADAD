@echo off
chcp 936 >nul
title SJDDADADAD
cd /d "E:\指挥dsh\FeLocal"

set PYW=%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe
if not exist "%PYW%" set PYW=pythonw

rem 检查服务是否已在跑（静默）
powershell -NoProfile -WindowStyle Hidden -Command "try{Invoke-WebRequest 'http://127.0.0.1:8770/api/state' -TimeoutSec 2 -UseBasicParsing|Out-Null;exit 0}catch{exit 1}"
if %errorlevel%==0 goto open

rem 启动服务
start "" /b "%PYW%" -X utf8 app.py

rem 等 2 秒让服务起来（用 ping 代替 timeout，不依赖控制台）
ping -n 3 127.0.0.1 >nul 2>&1

:open
start "" "http://127.0.0.1:8770/"
exit
