# -*- coding: utf-8 -*-
"""
可靠截图 —— 保证 E听说 可见后截图。

实测结论（2026-11-28）：
    * E听说 用 CEF 离屏渲染，PrintWindow 抓不到内容
    * 抖音等浏览器全屏窗口会持续抢前台
    * 只有「真实可见」的窗口才能被 ImageGrab 截到

所以流程是：
    1. 最小化遮挡它的浏览器窗口（临时）
    2. 把 E听说 提到前台
    3. 截图
    4. （可选）不还原浏览器 —— 用户做题时不需要

注意：不改 E听说 自己的位置（它拒绝外部 SetWindowPos 移动）。
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

user32 = ctypes.windll.user32
try:
    user32.SetProcessDPIAware()
except Exception:
    pass

SW_MINIMIZE = 6
SW_RESTORE = 9
SWP_NOSIZE = 0x0001
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

BROWSER_EXES = ("msedge", "chrome", "firefox", "brave", "opera")
_last_minimize = 0.0


def _pids_of(name: str) -> set[int]:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden",
             "-Command",
             f"Get-Process {name} -ErrorAction SilentlyContinue | "
             f"Select-Object -ExpandProperty Id"],
            capture_output=True, text=True, timeout=10,
            creationflags=0x08000000)
        return {int(x) for x in re.findall(r"\d+", r.stdout or "")}
    except Exception:
        return set()


def _visible_windows() -> list[tuple[int, str, int]]:
    out = []
    W = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        b = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, b, n + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        out.append((hwnd, b.value, pid.value))
        return True

    user32.EnumWindows(W(cb), 0)
    return out


def minimize_browsers(force: bool = False) -> int:
    """
    最小化浏览器窗口（抖音等）。5 秒内不重复执行。
    返回最小化数量。
    """
    global _last_minimize
    now = time.time()
    if not force and now - _last_minimize < 5:
        return 0
    _last_minimize = now

    pids = set()
    for nm in BROWSER_EXES:
        pids |= _pids_of(nm)
    if not pids:
        return 0

    n = 0
    for hwnd, title, pid in _visible_windows():
        if pid in pids:
            user32.ShowWindow(hwnd, SW_MINIMIZE)
            n += 1
    if n:
        time.sleep(0.35)
    return n


def current_rect(hwnd: int):
    r = wintypes.RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return (r.left, r.top, r.right, r.bottom)
    return None


def ensure_visible(hwnd: int) -> bool:
    """
    确保窗口可见且在能截到的地方。
    返回 True 表示可以截图。
    """
    if not hwnd or not user32.IsWindow(hwnd):
        return False

    # 最小化状态 → 还原
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.25)

    # 挡着的浏览器先收起来
    minimize_browsers()

    # 提到前台
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                        SWP_NOSIZE | SWP_SHOWWINDOW)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.4)

    # 还原置顶（避免一直压着用户）
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                        SWP_NOSIZE | SWP_SHOWWINDOW)

    r = current_rect(hwnd)
    if not r:
        return False
    return (r[2] - r[0]) > 200 and (r[3] - r[1]) > 150


def safe_grab(rect):
    """截图指定矩形"""
    from PIL import ImageGrab
    l, t, r, b = rect
    if r <= l or b <= t:
        return None
    return ImageGrab.grab(bbox=(l, t, r, b))


def grab_ets(crop=(0.0, 0.0, 1.0, 1.0)):
    """
    抓 E听说 窗口（先确保可见）。
    返回 (Image, window_dict) 或 (None, None)
    """
    from felocal import screen_ocr

    w = screen_ocr.find_ets_window()
    if not w:
        return None, None
    if not ensure_visible(w["hwnd"]):
        return None, w

    rect = current_rect(w["hwnd"]) or w["rect"]
    img = safe_grab(rect)
    if img is None:
        return None, w

    W, H = img.size
    box = (int(W * crop[0]), int(H * crop[1]),
           int(W * crop[2]), int(H * crop[3]))
    return img.crop(box), w


if __name__ == "__main__":
    img, w = grab_ets()
    print("窗口:", (w or {}).get("title"), (w or {}).get("size"))
    if img:
        out = os.path.join(os.path.dirname(HERE), "shot_grab.png")
        img.save(out)
        print(f"✓ {img.size} → {out}")
    else:
        print("✗ 失败")
