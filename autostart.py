# -*- coding: utf-8 -*-
"""
SJDDADADAD 开机自启安装器 / 卸载器

用法：
    python autostart.py install     安装开机自启（启动时静默起服务 + 自动开浏览器）
    python autostart.py uninstall   移除
    python autostart.py status      查看当前状态

实现：
  * 服务自启  → 注册表 HKCU\\...\\Run 指向一个无窗口的 VBS 启动器
  * 浏览器自启 → 启动器等端口就绪后再打开，避免白屏
  * 只写 HKCU（当前用户），不需要管理员权限
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
APP = os.path.join(HERE, "app.py")
PORT = os.environ.get("FELOCAL_PORT", "8770")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "FeLocal"
VBS = os.path.join(HERE, "fe_local_launcher.vbs")
LOG = os.path.join(HERE, "data", "autostart.log")

VBS_TEMPLATE = r'''Option Explicit
' SJDDADADAD 静默启动器 —— 由 autostart.py 生成，勿手改
Dim sh, fso, py, app, port, logf, i, ok, here
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

py   = "{py}"
app  = "{app}"
port = "{port}"
logf = "{log}"
here = "{here}"

' 0 = 隐藏窗口
sh.CurrentDirectory = here
sh.Run """" & py & """ -X utf8 """ & app & """", 0, False

' 等本地端口起来（最多 30 秒），再开浏览器，避免白屏
ok = False
For i = 1 To 60
    WScript.Sleep 500
    If PortOpen("127.0.0.1", CInt(port)) Then
        ok = True
        Exit For
    End If
Next

If ok Then
    sh.Run "http://127.0.0.1:" & port, 1, False
Else
    AppendLog logf, "启动超时：端口 " & port & " 未就绪"
End If

Function PortOpen(host, p)
    Dim c
    PortOpen = False
    On Error Resume Next
    Set c = CreateObject("MSXML2.XMLHTTP")
    c.open "GET", "http://" & host & ":" & p & "/api/state", False
    c.send
    If Err.Number = 0 Then PortOpen = True
    Err.Clear
    On Error GoTo 0
End Function

Sub AppendLog(path, msg)
    Dim f
    On Error Resume Next
    Set f = fso.OpenTextFile(path, 8, True)
    If Err.Number = 0 Then
        f.WriteLine "[" & Now & "] " & msg
        f.Close
    End If
    Err.Clear
    On Error GoTo 0
End Sub
'''


def _pyw() -> str:
    """优先用 pythonw.exe（完全无控制台窗口）"""
    d = os.path.dirname(PY)
    cand = os.path.join(d, "pythonw.exe")
    return cand if os.path.exists(cand) else PY


def _write_vbs() -> str:
    content = VBS_TEMPLATE.format(
        py=_pyw().replace("\\", "\\\\"),
        app=APP.replace("\\", "\\\\"),
        port=PORT,
        log=LOG.replace("\\", "\\\\"),
        here=HERE.replace("\\", "\\\\"),
    )
    # VBS 需要 ANSI 或 UTF-16LE with BOM；这里用 ANSI 兼容（全英文 + 中文注释用 UTF-16）
    with open(VBS, "w", encoding="utf-16") as f:
        f.write(content)
    return VBS


def _set_run(value: str | None) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as k:
        if value is None:
            try:
                winreg.DeleteValue(k, VALUE_NAME)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, value)


def _get_run() -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, VALUE_NAME)
            return v
    except FileNotFoundError:
        return None


def _port_open(timeout: float = 1.0) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", int(PORT)), timeout=timeout):
            return True
    except OSError:
        return False


def install() -> None:
    print("=" * 56)
    print(" SJDDADADAD · 安装开机自启")
    print("=" * 56)

    # 1) 检查 Python 能否跑起 app.py
    if not os.path.exists(APP):
        print(f"✗ 找不到 {APP}")
        return
    print(f"  应用     : {APP}")
    print(f"  解释器   : {_pyw()}")
    print(f"  端口     : {PORT}")

    # 2) 生成启动器
    vbs = _write_vbs()
    print(f"  启动器   : {vbs}")

    # 3) 写注册表
    cmd = f'wscript.exe "{vbs}"'
    _set_run(cmd)
    print(f"  注册表   : HKCU\\{RUN_KEY}\\{VALUE_NAME}")
    print(f"             = {cmd}")

    # 4) 确保 data 目录存在（日志要写）
    os.makedirs(os.path.dirname(LOG), exist_ok=True)

    print()
    print("✓ 已安装。下次登录 Windows 时会自动：")
    print("   1. 后台静默启动服务（无窗口）")
    print("   2. 等端口就绪后自动打开浏览器")
    print(f"   日志: {LOG}")
    print()
    print("  现在就想试？运行： python autostart.py test")


def uninstall() -> None:
    print("=" * 56)
    print(" SJDDADADAD · 移除开机自启")
    print("=" * 56)

    _set_run(None)
    print(f"  已删除注册表项 HKCU\\{RUN_KEY}\\{VALUE_NAME}")

    if os.path.exists(VBS):
        os.remove(VBS)
        print(f"  已删除启动器 {os.path.basename(VBS)}")

    print()
    print("✓ 已移除。不再随开机启动。")


def status() -> None:
    print("=" * 56)
    print(" SJDDADADAD · 自启状态")
    print("=" * 56)
    val = _get_run()
    if val:
        print(f"  自启      : 已启用")
        print(f"  命令      : {val}")
    else:
        print(f"  自启      : 未启用")

    print(f"  启动器    : {'存在' if os.path.exists(VBS) else '不存在'}  ({VBS})")
    print(f"  服务端口  : {'监听中' if _port_open() else '未监听'}  ({PORT})")

    # 进程检查
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" "
             "| Where-Object { $_.CommandLine -like '*app.py*' } "
             "| Select-Object -First 1 ProcessId,CommandLine | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        if out and out != "null":
            print(f"  运行进程  : {out[:120]}")
        else:
            print(f"  运行进程  : 未运行")
    except Exception as e:
        print(f"  运行进程  : 检查失败 {e}")


def test() -> None:
    """模拟一次开机自启：先杀掉现有服务，再跑启动器"""
    print("模拟开机自启…")
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" "
         "| Where-Object { $_.CommandLine -like '*app.py*' } "
         "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
        capture_output=True, timeout=20,
    )
    time.sleep(1.5)
    print(f"  现有服务已停止，端口占用: {_port_open()}")

    if not os.path.exists(VBS):
        print("  ✗ 启动器不存在，先运行 install")
        return

    subprocess.Popen(["wscript.exe", VBS])
    print("  已触发启动器，等待…")

    for i in range(30):
        time.sleep(0.6)
        if _port_open():
            print(f"  ✓ 服务已就绪（{round((i + 1) * 0.6, 1)} 秒）")
            print("  ✓ 浏览器应已打开")
            return
    print("  ✗ 30 秒内端口未就绪，检查 data/autostart.log")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "install":
        install()
    elif cmd == "uninstall":
        uninstall()
    elif cmd == "status":
        status()
    elif cmd == "test":
        test()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
