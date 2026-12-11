# -*- coding: utf-8 -*-
"""用 pythonw 静默启动 desk.py（不占控制台，不随父进程退出）"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PYW = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                   "Programs", "Python", "Python310", "pythonw.exe")
if not os.path.exists(PYW):
    PYW = "pythonw"

DETACHED = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def running() -> bool:
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" "
         "| Where-Object { $_.CommandLine -like '*desk.py*' } "
         "| Select-Object -ExpandProperty ProcessId"],
        capture_output=True, text=True, timeout=20)
    return bool((r.stdout or "").strip())


def main():
    if running():
        print("桌面程序已在运行")
        return
    p = subprocess.Popen(
        [PYW, "-X", "utf8", "desk.py"],
        cwd=HERE,
        creationflags=DETACHED | CREATE_NEW_PROCESS_GROUP,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        close_fds=True,
    )
    print(f"✓ 桌面程序已启动 PID {p.pid}")


if __name__ == "__main__":
    main()
