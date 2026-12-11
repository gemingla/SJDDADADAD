# -*- coding: utf-8 -*-
"""
SJDDADADAD 守护进程 —— 检测到 E听说 启动就自动拉起桌面程序。

这是用户要的核心功能：
    常驻后台（无窗口、无 CMD 弹窗）
        ↓ 每 0.5 秒检测一次 ETSShell 进程
    E听说 打开 → 自动启动 desk.py（如果没在跑）
        ↓
    E听说 关闭 → 桌面程序保留（可看历史答案），不强制关

开机自启用它，而不是直接启 desk.py —— 这样只在需要时才占内存。

用法：
    pythonw watcher.py            # 后台常驻（推荐）
    python  watcher.py            # 前台跑（调试用）
    python  watcher.py --once     # 只检测一次就退出
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from felocal import screen_ocr  # noqa: E402

kernel32 = ctypes.windll.kernel32

PYW = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                   "Programs", "Python", "Python310", "pythonw.exe")
if not os.path.exists(PYW):
    PYW = "pythonw"

DETACHED = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000

POLL = 0.5          # 检测间隔（秒）


def _enum_pids(exe: str) -> list[int]:
    """纯 Win32 枚举进程（不弹窗）"""
    try:
        return screen_ocr._enum_pids_by_name(exe)
    except Exception:
        return []


def _cmdline_has(pid: int, needle: str) -> bool:
    """
    纯 Win32 读进程命令行，判断是否含指定字符串。
    用 NtQueryInformationProcess + ReadProcessMemory 太复杂，
    这里用更简单的办法：CreateToolhelp32Snapshot 拿不到命令行，
    所以退回到「用 PID 判断 + 共享标记文件」。

    实际方案：desk.py 启动时写一个 pid 文件，watcher 检查
    pid 对应的进程是否还活着 —— 完全不用 PowerShell。
    """
    return False


DESK_PID_FILE = os.path.join(HERE, "data", "desk.pid")


def _pid_alive(pid: int) -> bool:
    """纯 Win32 判断 PID 是否存活"""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return False
    finally:
        kernel32.CloseHandle(h)


def desk_pids() -> list[int]:
    """
    桌面程序是否在跑 —— 读 pid 文件 + 验证进程存活。
    零子进程、零弹窗。
    """
    try:
        if not os.path.exists(DESK_PID_FILE):
            return []
        with open(DESK_PID_FILE, "r", encoding="utf-8") as f:
            pid = int((f.read() or "0").strip() or 0)
        if pid > 0 and _pid_alive(pid):
            return [pid]
    except Exception:
        pass
    return []


def write_pid_file(pid: int) -> None:
    os.makedirs(os.path.dirname(DESK_PID_FILE), exist_ok=True)
    with open(DESK_PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(pid))


def ensure_desk(log=print) -> bool:
    """确保桌面程序在运行；已运行则跳过"""
    if desk_pids():
        return False
    try:
        p = subprocess.Popen(
            [PYW, "-X", "utf8", "desk.py"],
            cwd=HERE,
            creationflags=DETACHED | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            close_fds=True,
        )
        log(f"[{time.strftime('%H:%M:%S')}] 检测到 E听说，已启动桌面程序 "
            f"PID {p.pid}")
        return True
    except Exception as e:
        log(f"[{time.strftime('%H:%M:%S')}] 启动桌面程序失败: {e}")
        return False





def main():
    once = "--once" in sys.argv
    verbose = "--verbose" in sys.argv or once

    def log(msg):
        if verbose:
            print(msg, flush=True)

    log("SJDDADADAD 守护进程启动")
    log(f"  检测间隔: {POLL} 秒")
    log(f"  桌面程序: {PYW}")
    log("  等待 E听说 启动…")

    last_ets = None
    last_desk_check = 0.0
    desk_alive = False

    while True:
        try:
            ets_on = bool(_enum_pids("ETSShell"))

            if ets_on != last_ets:
                if ets_on:
                    log(f"[{time.strftime('%H:%M:%S')}] E听说 已启动")
                else:
                    log(f"[{time.strftime('%H:%M:%S')}] E听说 已退出")
                last_ets = ets_on

            if ets_on:
                # desk.py 是否在跑（每 5 秒查一次，避免频繁开子进程）
                now = time.time()
                if now - last_desk_check > 5:
                    last_desk_check = now
                    desk_alive = bool(desk_pids())
                if not desk_alive:
                    ensure_desk(log)
                    desk_alive = True

            if once:
                return
        except Exception as e:
            log(f"[{time.strftime('%H:%M:%S')}] 检测出错: {e}")

        time.sleep(POLL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n守护进程已退出")
