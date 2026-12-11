# -*- coding: utf-8 -*-
"""安装开机自启：watcher（守护）+ memwatch（内存读取，需手动提权一次）"""
import os
import sys
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
PYW = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                   "Programs", "Python", "Python310", "pythonw.exe")
if not os.path.exists(PYW):
    PYW = "pythonw"

VBS = os.path.join(HERE, "fe_watcher.vbs")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "FeLocalWatcher"


def make_vbs() -> str:
    lines = [
        'Option Explicit',
        'Dim sh',
        'Set sh = CreateObject("WScript.Shell")',
        'sh.CurrentDirectory = "' + HERE + '"',
        'sh.Run """' + PYW + '"" -X utf8 watcher.py", 0, False',
    ]
    with open(VBS, "w", encoding="utf-16") as f:
        f.write("\r\n".join(lines) + "\r\n")
    return VBS


def install() -> None:
    v = make_vbs()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, 'wscript.exe "' + v + '"')
    print("✓ 启动器:", v)
    print("✓ 开机自启:", NAME)
    print()
    print("开机后 watcher.py 常驻，检测到 E听说 就启动桌面程序。")
    print("注意：内存守护 memwatch.py 需要管理员权限，")
    print("      开机后手动运行一次 run_memwatch_admin.py")


def uninstall() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, NAME)
        print("✓ 已移除开机自启")
    except FileNotFoundError:
        print("开机自启本来就没有")
    if os.path.exists(VBS):
        os.remove(VBS)
        print("✓ 已删除启动器")


def status() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, NAME)
        print("开机自启: ✓", v)
    except FileNotFoundError:
        print("开机自启: ✗ 未设置")
    print("启动器:", "✓ " + VBS if os.path.exists(VBS) else "✗ 不存在")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "install"
    {"install": install, "uninstall": uninstall, "status": status}.get(
        cmd, status)()
