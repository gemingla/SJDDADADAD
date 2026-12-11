# -*- coding: utf-8 -*-
"""
内存守护启动器 —— 提权并以独立进程常驻。

关键：用 DETACHED_PROCESS，脱离父进程，UAC 的中间进程退出后仍存活。
"""
import ctypes
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "memwatch.py")
PYW = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                   "Programs", "Python", "Python310", "pythonw.exe")
if not os.path.exists(PYW):
    PYW = "pythonw"

DETACHED = 0x00000008
NEW_GROUP = 0x00000200
NO_WINDOW = 0x08000000


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() == 1
    except Exception:
        return False


def already_running() -> bool:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden",
             "-Command",
             "Get-CimInstance Win32_Process "
             "-Filter \"Name='pythonw.exe' or Name='python.exe'\" "
             "| Where-Object { $_.CommandLine -like '*memwatch.py*' } "
             "| Select-Object -ExpandProperty ProcessId"],
            capture_output=True, text=True, timeout=10,
            creationflags=NO_WINDOW)
        return bool((r.stdout or "").strip())
    except Exception:
        return False


def start():
    """已提权：启动 memwatch 并脱离父进程"""
    if already_running():
        print("内存守护已在运行")
        return
    p = subprocess.Popen(
        [PYW, "-X", "utf8", SCRIPT],
        cwd=HERE,
        creationflags=DETACHED | NEW_GROUP | NO_WINDOW,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        close_fds=True,
    )
    print(f"✓ 内存守护已启动 PID {p.pid}")


def main():
    if is_admin():
        start()
        return

    print("读 E听说 内存需要管理员权限（只读，不改配置）")
    print("请在 UAC 窗口点「是」")
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable,
        f'-X utf8 "{os.path.abspath(__file__)}"', HERE, 0)
    print("✓ 已提交" if rc > 32 else f"✗ 失败 {rc}")


if __name__ == "__main__":
    main()
