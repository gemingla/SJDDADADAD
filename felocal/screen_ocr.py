# -*- coding: utf-8 -*-
"""
E听说 窗口识别 + OCR —— 纯 Win32，不调 PowerShell。

修复点：
    之前用 subprocess 调 PowerShell 查进程名，每次都会闪 CMD 窗口
    （2 秒一次 = 疯狂闪）。现在改用 Win32 API 直接查，零弹窗。
"""
from __future__ import annotations

import ctypes
import os
import re
import time
from ctypes import wintypes
from difflib import SequenceMatcher

HERE = os.path.dirname(os.path.abspath(__file__))
TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi
try:
    user32.SetProcessDPIAware()
except Exception:
    pass

# ─────────────── 纯 Win32 进程名查询 ───────────────
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _proc_name_win32(pid: int) -> str:
    """
    用 QueryFullProcessImageNameW 拿进程名 —— 不弹窗、不用 PowerShell。
    """
    if not pid:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        # 降级：用 psapi 拿模块名
        try:
            h2 = kernel32.OpenProcess(0x0410, False, pid)   # VM_READ|QUERY_INFO
            if h2:
                buf = ctypes.create_unicode_buffer(1024)
                n = wintypes.DWORD(1024)
                if psapi.GetModuleBaseNameW(h2, None, buf, n):
                    kernel32.CloseHandle(h2)
                    return buf.value.lower()
                kernel32.CloseHandle(h2)
        except Exception:
            pass
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            name = os.path.basename(buf.value)
            return name.lower().replace(".exe", "")
    finally:
        kernel32.CloseHandle(h)
    return ""


# ─────────────── 窗口识别 ───────────────
TITLE_EXACT = ("E听说", "e听说", "易听说", "ETS100")
EXE_HINTS = ("etsshell", "ets100", "yiting", "etsapp", "ets_client")
EXE_BLOCK = ("chrome", "msedge", "firefox", "brave", "opera", "code",
             "devenv", "pycharm", "idea", "notepad", "windowsterminal",
             "cmd", "powershell", "pwsh", "conhost", "python", "pythonw",
             "wps", "winword", "excel", "deepseek", "explorer")
TITLE_BLOCK = ("fe local", "felocaloverlay", "deepseek", "github",
               "stack", "visual studio", "离线题库")

# 进程名缓存（避免每次枚举都查）
_name_cache: dict[int, tuple[str, float]] = {}


def _proc_name(pid: int) -> str:
    now = time.time()
    hit = _name_cache.get(pid)
    if hit and now - hit[1] < 30:
        return hit[0]
    name = _proc_name_win32(pid)
    _name_cache[pid] = (name, now)
    if len(_name_cache) > 200:
        for k in [k for k, v in _name_cache.items() if now - v[1] > 120]:
            _name_cache.pop(k, None)
    return name


def find_ets_window() -> dict | None:
    """找 E听说 主窗口"""
    hits: list[dict] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        tl = title.lower()
        if any(k in tl for k in TITLE_BLOCK):
            return True

        # 最小化时窗口尺寸很小，先还原再判断
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)      # SW_RESTORE
            time.sleep(0.1)

        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w < 600 or h < 400:
            return True

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = _proc_name(pid.value)
        if any(k in exe for k in EXE_BLOCK):
            return True

        score = 0
        if any(k in exe for k in EXE_HINTS):
            score += 10
        if any(k in title for k in TITLE_EXACT):
            score += 6
        if score <= 0:
            return True

        hits.append({"hwnd": hwnd, "title": title, "pid": pid.value,
                     "exe": exe, "rect": (r.left, r.top, r.right, r.bottom),
                     "size": (w, h), "score": score})
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    if not hits:
        return None
    hits.sort(key=lambda x: (x["score"], x["size"][0] * x["size"][1]), reverse=True)
    return hits[0]


# ─────────────── 进程存活（纯 Win32） ───────────────
def _enum_pids_by_name(target: str) -> list[int]:
    """枚举指定名字的进程 PID，纯 Win32"""
    out = []
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID or not snap:
        return out
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                nm = pe.szExeFile.lower().strip()
                # szExeFile 带 .exe 后缀（如 'ETSShell.exe'），两种形式都认
                if nm == target.lower() or nm == target.lower() + ".exe":
                    out.append(int(pe.th32ProcessID))
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return out


_ets_cache = {"ts": 0.0, "running": False}


def is_ets_running() -> bool:
    """
    E听说 是否在运行（纯 Win32，不弹窗）。

    缓存 0.4 秒 —— 调用方按 0.5 秒轮询，缓存不会拖慢响应，
    但能避免同一轮里重复枚举进程。
    """
    now = time.time()
    if now - _ets_cache["ts"] < 0.4:
        return _ets_cache["running"]
    pids = _enum_pids_by_name("ETSShell")
    alive = bool(pids)
    _ets_cache["ts"] = now
    _ets_cache["running"] = alive
    return alive


# ─────────────── 截图 ───────────────
def set_topmost(hwnd: int, on: bool) -> bool:
    """置顶 / 取消置顶（不受前台锁定限制）"""
    try:
        SW_RESTORE = 9
        HWND_TOPMOST = -1
        HWND_NOTOPMOST = -2
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.15)

        target = HWND_TOPMOST if on else HWND_NOTOPMOST
        user32.SetWindowPos(hwnd, target, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        if on:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def bring_to_front(hwnd: int) -> bool:
    """
    把窗口提到最前。

    实测：抖音等应用会主动抢回前台，SetForegroundWindow 后
    0.5 秒内就被覆盖。所以截图必须用 capture_topmost()，
    在置顶期间完成。
    """
    return set_topmost(hwnd, True)


def capture_topmost(hwnd: int, rect, crop=(0.0, 0.0, 1.0, 1.0)):
    """
    置顶 → 截图 → 还原。这是唯一可靠的方式。
    """
    set_topmost(hwnd, True)
    time.sleep(0.28)
    try:
        return capture(rect, crop)
    finally:
        set_topmost(hwnd, False)


def capture(rect, crop=(0.0, 0.06, 1.0, 0.96)):
    from PIL import ImageGrab
    l, t, r, b = rect
    w, h = r - l, b - t
    return ImageGrab.grab(bbox=(
        l + int(w * crop[0]), t + int(h * crop[1]),
        l + int(w * crop[2]), t + int(h * crop[3])))


def capture_regions(rect):
    return [
        ("题干区", capture(rect, (0.02, 0.10, 0.98, 0.50))),
        ("中部",   capture(rect, (0.02, 0.30, 0.98, 0.70))),
        ("全内容", capture(rect, (0.0, 0.06, 1.0, 0.96))),
    ]


# ─────────────── OCR ───────────────
_ready = False


def _init():
    global _ready
    if _ready:
        return True
    try:
        import pytesseract
        if os.path.exists(TESSERACT):
            pytesseract.pytesseract.tesseract_cmd = TESSERACT
        pytesseract.get_tesseract_version()
        _ready = True
        return True
    except Exception:
        return False


def ocr(img, psm: int = 6) -> str:
    if not _init():
        return ""
    import pytesseract
    from PIL import ImageOps
    try:
        w, h = img.size
        big = img.resize((int(w * 1.6), int(h * 1.6)), 3)
        g = ImageOps.autocontrast(ImageOps.grayscale(big), cutoff=2)
        return pytesseract.image_to_string(
            g, lang="eng+chi_sim", config=f"--psm {psm} --oem 3")
    except Exception:
        try:
            return pytesseract.image_to_string(img, lang="eng", config="--psm 6")
        except Exception:
            return ""


# ─────────────── 文本匹配 ───────────────
_PUNCT = re.compile(r"[^\w\s'’]", re.UNICODE)
_WS = re.compile(r"\s+")
_FIX = (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'))


def norm(s: str) -> str:
    s = (s or "").lower()
    for a, b in _FIX:
        s = s.replace(a, b)
    s = _PUNCT.sub(" ", s)
    return _WS.sub(" ", s).strip()


def similarity(needle: str, hay: str) -> float:
    n, h = norm(needle), norm(hay)
    if not n or not h:
        return 0.0
    if h in n:
        return 1.0
    if n in h:
        return 0.95
    nw, hw = set(n.split()), set(h.split())
    if not nw or not hw:
        return 0.0
    inter = len(nw & hw)
    jac = inter / len(nw | hw)
    cover = inter / len(hw)
    seq = SequenceMatcher(None, n, h).ratio()
    score = max(jac * 1.15, seq, cover * 0.9) if len(hw) > 4 \
        else max(jac * 1.2, seq, cover * 0.85)
    ratio = len(n) / max(1, len(h))
    if ratio > 6:
        score *= 0.85
    return min(1.0, score)


_index: dict[str, list[int]] = {}
_cands: list[dict] = []
_index_ready = False


def build_index(questions: list[dict]) -> None:
    global _index, _cands, _index_ready
    _index = {}
    _cands = questions
    for i, q in enumerate(questions):
        words = set(norm(q.get("stem") or "").split())
        for o in (q.get("options") or []):
            t = o.get("text") if isinstance(o, dict) else str(o)
            words |= set(norm(t).split())
        for a in (q.get("answers") or [])[:3]:
            words |= set(norm(str(a)).split())
        words |= set(norm(q.get("note") or "").split())
        for w in words:
            if len(w) >= 3:
                _index.setdefault(w, []).append(i)
    _index_ready = True


def match(ocr_text: str, threshold: float = 0.55):
    if not ocr_text.strip() or not _cands:
        return -1, 0.0, None
    words = {w for w in norm(ocr_text).split() if len(w) >= 3}
    cand_idx: set[int] = set()
    for w in words:
        for i in _index.get(w, ()):
            cand_idx.add(i)
    if not cand_idx:
        cand_idx = set(range(len(_cands)))

    best = (-1, 0.0)
    for i in cand_idx:
        q = _cands[i]
        stem = (q.get("stem") or "").strip()
        if stem in ("关键句", "朗读提示", "中英对照"):
            continue
        sc = 0.0
        if stem and re.search(r"[a-zA-Z]{4,}", stem):
            sc = similarity(ocr_text, stem)
        for o in (q.get("options") or []):
            t = o.get("text") if isinstance(o, dict) else str(o)
            sc = max(sc, similarity(ocr_text, t) * 0.8)
        for a in (q.get("answers") or [])[:3]:
            a = str(a)
            if len(a) >= 20:
                sc = max(sc, similarity(ocr_text, a) * 0.75)
        note = q.get("note") or ""
        if len(note) >= 20:
            sc = max(sc, similarity(ocr_text, note) * 0.75)
        if sc > best[1]:
            best = (i, sc)
    i, sc = best
    return (i, sc, _cands[i]) if sc >= threshold else (-1, sc, None)


def scan(questions: list[dict], threshold: float = 0.55,
         early_stop: bool = True) -> dict:
    if not _index_ready or _cands is not questions:
        build_index(questions)
    win = find_ets_window()
    if not win:
        return {"ok": False, "error": "没找到 E听说 窗口",
                "running": is_ets_running()}
    best = (-1, 0.0, None, "")
    for name, img in capture_regions(win["rect"]):
        txt = ocr(img)
        if not txt.strip():
            continue
        i, sc, q = match(txt, threshold)
        if sc > best[1]:
            best = (i, sc, q, txt)
        if early_stop and i >= 0 and sc >= 0.85:
            break
    i, sc, q, txt = best
    return {"ok": i >= 0, "window": win["title"], "index": i,
            "score": round(sc, 3), "question": q,
            "ocrLen": len(txt), "ocrSample": (txt or "")[:260],
            "error": "" if i >= 0 else ("未匹配" if txt else "OCR 没识别到文字")}


if __name__ == "__main__":
    print("E听说 运行:", is_ets_running())
    w = find_ets_window()
    if w:
        print("窗口:", w["title"], "| 进程:", w["exe"], "| PID:", w["pid"])
    else:
        print("没找到窗口")
    print("Tesseract:", "OK" if _init() else "不可用")
