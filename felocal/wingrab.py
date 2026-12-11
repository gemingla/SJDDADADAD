# -*- coding: utf-8 -*-
"""
用 PrintWindow 直接抓窗口内容 —— 不受遮挡影响。

原理：
    PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT) 让窗口把自己
    画到我们提供的 DC 上，跟它在屏幕上是否被遮挡无关。

这是抓后台窗口的标准做法。PW_RENDERFULLCONTENT (0x2)
是 Win8.1+ 的 flag，能抓到 DirectComposition 渲染的内容
（Electron/CEF 需要这个）。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 0x00000002
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wt.DWORD * 3),
    ]


def grab_window(hwnd: int, client_only: bool = False):
    """
    抓窗口内容，返回 PIL.Image；失败返回 None。

    client_only=True 时只抓客户区（不含标题栏）。
    """
    try:
        from PIL import Image
    except Exception:
        return None

    if client_only:
        r = wt.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        origin = wt.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        ox, oy = origin.x, origin.y
    else:
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        ox, oy = r.left, r.top

    if w <= 0 or h <= 0:
        return None

    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return None

    mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
    gdi32.SelectObject(mfc_dc, bmp)

    ok = False
    try:
        # 先试 PW_RENDERFULLCONTENT（Electron/CEF 需要）
        ok = bool(user32.PrintWindow(hwnd, mfc_dc, PW_RENDERFULLCONTENT))
        if not ok:
            ok = bool(user32.PrintWindow(hwnd, mfc_dc, 0))
        if not ok:
            return None

        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = w
        bi.bmiHeader.biHeight = -h        # 负数 = 自上而下
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        bi.bmiHeader.biCompression = 0

        buf_len = w * h * 4
        buf = ctypes.create_string_buffer(buf_len)
        got = gdi32.GetDIBits(mfc_dc, bmp, 0, h, buf,
                              ctypes.byref(bi), DIB_RGB_COLORS)
        if not got:
            return None

        img = Image.frombuffer("RGBA", (w, h), buf.raw,
                               "raw", "BGRA", 0, 1).convert("RGB")
        return img
    except Exception:
        return None
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mfc_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def grab_ets():
    """抓 E听说 窗口"""
    from felocal import screen_ocr
    w = screen_ocr.find_ets_window()
    if not w:
        return None, None
    img = grab_window(w["hwnd"], client_only=False)
    return img, w


if __name__ == "__main__":
    img, w = grab_ets()
    print("窗口:", (w or {}).get("title"), (w or {}).get("size"))
    if img:
        out = os.path.join(os.path.dirname(HERE), "shot_print.png")
        img.save(out)
        print(f"✓ 抓取成功 {img.size} → {out}")
    else:
        print("✗ 抓取失败")
