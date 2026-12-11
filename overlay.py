# -*- coding: utf-8 -*-
"""
Fe Local 悬浮窗 v3 —— 离线题库 + OCR 自动跟题。

与 v2 的区别：
    * 答案来自本地 SQLite 题库，不联网、不占会话
      → 与 E听说 客户端天然共存，不会互相踢号
    * OCR 匹配走题库（240 题全量），不再只限当前作业
    * 抓包场景：拿到 entity_id + order 时精确查

操作：
    F7        显示 / 隐藏
    F8        鼠标穿透
    F9        开始 / 停止 OCR 自动跟题
    ↑ / ↓     手动翻题
    Ctrl+滚轮 调透明度
    拖顶部条  移动
    双击答案  复制
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import tkinter as tk
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from felocal import bank  # noqa: E402

BASE = "http://127.0.0.1:8770"
POLL_MS = 800

# 配色（半透明下也要清晰）
BG = "#ffffff"
BG_HEAD = "#ffe9f3"
FG = "#1f1226"
FG_DIM = "#6b5a75"
PINK = "#e84a86"
GOOD = "#065f42"
GOOD_BG = "#ccf7e4"
LINE = "#f0cfe0"

try:
    import ctypes
    user32 = ctypes.windll.user32
except Exception:
    user32 = None


class FloatBar:
    def __init__(self, alpha: float = 0.8):
        self.items: list[dict] = []
        self.idx = 0
        self.cur = None
        self.hw_name = ""
        self.through = False
        self.hidden = False
        self.base_alpha = alpha
        self.auto = False
        self.auto_hits = 0
        self.auto_miss = 0
        self.last_sig = None
        self._cand = None
        self._cand_n = 0
        self._bank_ok = False

        self.root = tk.Tk()
        self.root.title("SJDDADADADOverlay")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", alpha)
        self.root.configure(bg=BG)

        self._place()
        self._build()
        self._keys()
        self._hotkeys()

        # 启动即载入本地题库（离线）
        threading.Thread(target=self._load_bank, daemon=True).start()
        # 后台轮询网页端同步的题目（如果有）
        threading.Thread(target=self._poll, daemon=True).start()

    # ─────────── 位置 ───────────
    def _place(self):
        try:
            user32.SetProcessDPIAware()
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        except Exception:
            sw, sh = 1920, 1080
        w, h = 430, 210
        self.root.geometry(f"{w}x{h}+{sw - w - 36}+{sh - h - 120}")

    # ─────────── UI ───────────
    def _build(self):
        head = tk.Frame(self.root, bg=BG_HEAD, height=26)
        head.pack(fill="x")
        head.pack_propagate(False)
        self.head = head

        self.title = tk.Label(head, text="SJDDADADAD", bg=BG_HEAD, fg=FG,
                              font=("Microsoft YaHei UI", 8, "bold"))
        self.title.pack(side="left", padx=8)

        self.count = tk.Label(head, text="", bg=BG_HEAD, fg=FG_DIM,
                              font=("Consolas", 8))
        self.count.pack(side="left", padx=4)

        for txt, cmd in (("✕", self.close), ("▣", self.toggle_through),
                         ("◉", self.toggle_auto), ("—", self.toggle_hide)):
            b = tk.Label(head, text=txt, bg=BG_HEAD, fg=PINK,
                         font=("Segoe UI", 10, "bold"), cursor="hand2", width=3)
            b.pack(side="right")
            b.bind("<Button-1>", lambda e, c=cmd: c())
            b.bind("<Enter>", lambda e, w=b: w.configure(bg="#ffd0e2"))
            b.bind("<Leave>", lambda e, w=b: w.configure(bg=BG_HEAD))
            if txt == "◉":
                self.auto_btn = b

        self.stem = tk.Label(self.root, text="题库载入中…",
                             bg=BG, fg=FG, anchor="w", justify="left",
                             wraplength=400,
                             font=("Microsoft YaHei UI", 9, "bold"),
                             padx=9, pady=5)
        self.stem.pack(fill="x")
        tk.Frame(self.root, bg=PINK, height=2).pack(fill="x")

        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.cv = tk.Canvas(wrap, bg=BG, bd=0, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=self.cv.yview, width=7)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.box = tk.Frame(self.cv, bg=BG)
        self.win = self.cv.create_window((0, 0), window=self.box, anchor="nw")
        self.box.bind("<Configure>",
                      lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>",
                     lambda e: self.cv.itemconfig(self.win, width=e.width))

        foot = tk.Frame(self.root, bg=BG_HEAD, height=26)
        foot.pack(fill="x", side="bottom")
        foot.pack_propagate(False)
        self.foot = foot
        self.foot_lbl = tk.Label(foot, text="", bg=BG_HEAD, fg=FG_DIM,
                                 font=("Microsoft YaHei UI", 7),
                                 anchor="w", padx=8)
        self.foot_lbl.pack(side="left")

        close_btn = tk.Label(foot, text="关闭 ✕", bg="#ffc7dd", fg="#8c1f47",
                             font=("Microsoft YaHei UI", 8, "bold"),
                             cursor="hand2", padx=10, pady=2)
        close_btn.pack(side="right", padx=(2, 6))
        close_btn.bind("<Button-1>", lambda e: self.close())
        close_btn.bind("<Enter>", lambda e: close_btn.configure(bg="#ff9dc5"))
        close_btn.bind("<Leave>", lambda e: close_btn.configure(bg="#ffc7dd"))

        for w in (head, self.title, self.count):
            w.bind("<Button-1>", self._drag0)
            w.bind("<B1-Motion>", self._drag1)
        for w in (self.cv, self.box):
            w.bind("<MouseWheel>",
                   lambda e: self.cv.yview_scroll(int(-e.delta / 120), "units"))

    def _keys(self):
        r = self.root
        r.bind("<Escape>", lambda e: self.close())
        r.bind("<Up>", lambda e: self.step(-1))
        r.bind("<Down>", lambda e: self.step(1))
        r.bind("<Control-MouseWheel>",
               lambda e: self.alpha(0.06 if e.delta > 0 else -0.06))

    def _hotkeys(self):
        if not user32:
            return

        def loop():
            st = {0x76: False, 0x77: False, 0x78: False}  # F7 F8 F9
            while True:
                ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
                for vk in (0x76, 0x77, 0x78):
                    down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                    if down and not st[vk]:
                        st[vk] = True
                        if vk == 0x76:
                            self.root.after(0, self.close if ctrl else self.toggle_hide)
                        elif vk == 0x77:
                            self.root.after(0, self.toggle_through)
                        else:
                            self.root.after(0, self.toggle_auto)
                    elif not down:
                        st[vk] = False
                time.sleep(0.06)

        threading.Thread(target=loop, daemon=True).start()

    # ─────────── 窗口动作 ───────────
    def _drag0(self, e):
        self._dx, self._dy = e.x, e.y

    def _drag1(self, e):
        self.root.geometry(
            f"+{self.root.winfo_x() + e.x - self._dx}"
            f"+{self.root.winfo_y() + e.y - self._dy}")

    def alpha(self, d):
        self.base_alpha = max(0.28, min(1.0, self.base_alpha + d))
        self.root.attributes("-alpha", self.base_alpha)
        self._hint()

    def toggle_through(self):
        if not user32:
            return
        GWL_EXSTYLE, LAYERED, TRANSP = -20, 0x80000, 0x20
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        st = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        st = (st & ~TRANSP) if self.through else (st | LAYERED | TRANSP)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, st)
        self.through = not self.through
        self._hint()

    def toggle_hide(self):
        if self.hidden:
            self.root.deiconify()
            self.root.attributes("-alpha", self.base_alpha)
        else:
            self.root.withdraw()
        self.hidden = not self.hidden

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    # ─────────── 题库 ───────────
    def _load_bank(self):
        """载入本地题库（离线，不需要服务）"""
        try:
            s = bank.stats()
            self._bank_ok = s["questions"] > 0
            self.root.after(0, lambda: self._on_bank(s))
        except Exception as e:
            self.root.after(0, lambda: self._on_bank_error(str(e)))

    def _on_bank(self, s):
        if s["questions"] == 0:
            self.stem.configure(text="题库为空")
            self.foot_lbl.configure(text="先在网页端点「同步题库」")
            return
        # 默认显示第一题
        try:
            import sqlite3
            c = bank._connect()
            row = c.execute(
                "SELECT q.* FROM question q LIMIT 1").fetchone()
            if row:
                self.items = [bank._row_to_q(row)]
                self.idx = 0
                self._show(self.items[0])
        except Exception:
            pass
        self._hint()

    def _on_bank_error(self, err):
        self.stem.configure(text=f"题库读取失败: {err[:60]}")

    # ─────────── 渲染 ───────────
    def _hint(self):
        tip = f"{self.idx + 1}/{len(self.items)}" if self.items else "空"
        flags = []
        if self.auto:
            flags.append(f"跟题✓{self.auto_hits}")
        else:
            flags.append("跟题关")
        if self.through:
            flags.append("穿透")
        flags.append(f"{int(self.base_alpha * 100)}%")
        self.foot_lbl.configure(
            text=f"{tip} · " + " · ".join(flags) + " · F9跟题 F8穿透 F7隐藏")

    def _show(self, q: dict):
        self.cur = q
        stem = q.get("stem") or "(无题干)"
        self.stem.configure(text=stem[:180])
        sec = q.get("typeLabel") or q.get("group") or ""
        self.title.configure(
            text=(f"Fe Local · {sec}" if sec else "SJDDADADAD"))
        self.count.configure(text=f"{self.idx + 1}/{len(self.items)}")

        for w in self.box.winfo_children():
            w.destroy()

        opts = q.get("options") or []
        ans = q.get("answers") or []

        if opts:
            for o in opts:
                lb = o.get("label") if isinstance(o, dict) else ""
                tx = o.get("text") if isinstance(o, dict) else str(o)
                hit = (q.get("correct") and
                       str(lb).upper() == str(q.get("correct")).upper())
                self._row(f"{lb}. {tx}", hit=bool(hit))
            if q.get("correct"):
                self._row(f"✓ 答案：{q['correct']}", main=True)
        elif ans:
            for i, a in enumerate(ans[:6], 1):
                self._row(a if len(ans) == 1 else f"{i}. {a}", main=(i <= 2))
        elif q.get("note"):
            self._row(q["note"], dim=True)
        else:
            self._row("(无文字答案)", dim=True)

        self._hint()

    def _row(self, text, main=False, hit=False, dim=False):
        bg = "#a8f0cd" if hit else (GOOD_BG if main else "#ffffff")
        fg = GOOD if (main or hit) else (FG_DIM if dim else FG)
        outer = tk.Frame(self.box, bg=LINE)
        outer.pack(fill="x", padx=(5, 2), pady=1)
        lb = tk.Label(outer, text=text, bg=bg, fg=fg, anchor="w",
                      justify="left", wraplength=380,
                      font=("Microsoft YaHei UI", 9,
                            "bold" if (main or hit) else "normal"),
                      padx=7, pady=3, cursor="hand2")
        lb.pack(fill="x", padx=1, pady=1)
        lb.bind("<Double-Button-1>", lambda e, t=text: self._copy(t))

    def _copy(self, t):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(t)
            self.foot_lbl.configure(text="已复制")
        except Exception:
            pass

    def step(self, d):
        if not self.items:
            return
        self.idx = (self.idx + d) % len(self.items)
        self._show(self.items[self.idx])

    # ─────────── OCR 跟题 ───────────
    def toggle_auto(self):
        self.auto = not self.auto
        if self.auto:
            self._cand = None
            self._cand_n = 0
            self.auto_hits = self.auto_miss = 0
            threading.Thread(target=self._auto_loop, daemon=True).start()
            self.foot_lbl.configure(text="跟题已开启，识别屏幕中…")
        else:
            self._hint()
        self._hint()

    def _auto_loop(self):
        """OCR 跟题循环：截屏 → 识别 → 查题库 → 连续确认后切题"""
        from felocal import screen_ocr
        while self.auto:
            try:
                win = screen_ocr.find_ets_window()
                if not win:
                    self.root.after(0, lambda: self.foot_lbl.configure(
                        text="没找到 E听说 窗口"))
                    time.sleep(2.5)
                    continue

                best = (-1, 0.0)
                for _, img in screen_ocr.capture_regions(win["rect"]):
                    txt = screen_ocr.ocr(img)
                    if not txt.strip():
                        continue
                    hits = bank.match_by_text(txt, limit=3)
                    if hits and hits[0]["score"] > best[1]:
                        best = (hits[0]["score"], hits[0])

                sc, q = best if best[0] > 0 else (0.0, None)
                if not q or sc < 0.55:
                    self.auto_miss += 1
                    self.root.after(0, lambda: self.foot_lbl.configure(
                        text=f"未识别到题目（置信 {sc:.2f}）"))
                    time.sleep(2.0)
                    continue

                # 防抖：连续 2 次命中同一题才切
                key = f"{q.get('real_id')}:{q.get('ord')}"
                if key == self._cand:
                    self._cand_n += 1
                else:
                    self._cand, self._cand_n = key, 1

                if self._cand_n < 2:
                    self.root.after(0, lambda: self.foot_lbl.configure(
                        text=f"确认中… {sc:.2f}"))
                    time.sleep(1.2)
                    continue

                self.auto_hits += 1
                self.root.after(0, lambda qq=q: self._auto_show(qq, sc))
                time.sleep(2.5)
            except Exception as e:
                self.root.after(0, lambda: self.foot_lbl.configure(
                    text=f"跟题出错: {str(e)[:40]}"))
                time.sleep(3)

    def _auto_show(self, q, score):
        self.items = [q]
        self.idx = 0
        self._show(q)
        self.foot_lbl.configure(text=f"已定位 · 置信 {score:.2f}")

    # ─────────── 网页端同步（可选） ───────────
    def _poll(self):
        while True:
            try:
                with urllib.request.urlopen(BASE + "/api/overlay", timeout=3) as r:
                    d = json.loads(r.read().decode())
                if d.get("ok") and d.get("sig") != self.last_sig:
                    self.last_sig = d.get("sig")
                    items = d.get("items") or []
                    if items:
                        self.root.after(0, lambda it=items, dd=d:
                                        self._apply_remote(it, dd))
            except Exception:
                pass
            time.sleep(POLL_MS / 1000)

    def _apply_remote(self, items, d):
        self.items = items
        self.idx = max(0, min(int(d.get("index", 0)), len(items) - 1))
        self.hw_name = d.get("homework") or ""
        self._show(items[self.idx])

    def run(self):
        self.root.mainloop()


def main():
    a = 0.8
    for i, s in enumerate(sys.argv):
        if s == "--alpha" and i + 1 < len(sys.argv):
            try:
                a = float(sys.argv[i + 1])
            except ValueError:
                pass
    FloatBar(alpha=a).run()


if __name__ == "__main__":
    main()
