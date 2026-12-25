# -*- coding: utf-8 -*-
"""
SJDDADADAD 独立桌面版 —— 纯内存跟题窗口。

只有一件事：内嵌读取 E听说 进程内存（每 0.5 秒），自动定位当前题目，
从 E听说 本地资源包取答案实时显示。

设计约束（v2.0.0 精简版）：
  * 没有本地题库（不建 bank.db、不存任何数据到本地）
  * 没有作业列表、没有搜索
  * 没有一键完成（词汇一键完成只在网页端）
  * 纯离线跟题：不联网、不登录、不占会话
  * 使用者自己双击启动（需要管理员权限读内存），不随 E听说 自动启动

运行数据只放在进程内存里（localpack.set_memory_probe），不写磁盘。
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk


def _ensure_single_instance() -> bool:
    """命名 Mutex 防多开：已运行则激活已有窗口并退出"""
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW(None, False, "SJDDADADAD_DeskSingleInstance_Mutex")
    if k32.GetLastError() == 183:   # ERROR_ALREADY_EXISTS
        hwnd = u32.FindWindowW(None, "SJDDADADAD · 内存跟题（纯离线）")
        if hwnd:
            u32.ShowWindow(hwnd, 9)
            u32.SetForegroundWindow(hwnd)
        return False
    return True


def _ensure_admin() -> bool:
    """读 E听说 内存需要管理员权限。未提权则用 runas 重启自己一次后退出。
    必须在单实例检查之后调用，避免已有窗口时重复弹 UAC。"""
    k32 = ctypes.windll.kernel32
    if ctypes.windll.shell32.IsUserAnAdmin():
        return True
    try:
        if getattr(sys, "frozen", False):
            exe = sys.executable
            params = "--elevated"
        else:
            exe = sys.executable
            params = f'"{os.path.abspath(__file__)}" --elevated'
        # ShellExecuteW runas：成功返回 >32
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, HERE, 1)
        return int(rc or 0) <= 32
    except Exception:
        return False

HERE = (os.path.dirname(os.path.abspath(sys.executable))
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))

from felocal import localpack, screen_ocr  # noqa: E402

BG = "#fdf6f9"
BG2 = "#ffffff"
BG_HEAD = "#ffe9f3"
FG = "#1f1226"
FG2 = "#5b4a66"
FG3 = "#8b7a94"
PINK = "#e84a86"
PINK_SOFT = "#ffd9e8"
GOOD = "#065f42"
GOOD_BG = "#d4f7e6"
LINE = "#f0d3e2"
SEL = "#ffe3ef"


class App:
    def __init__(self):
        self.questions: list[dict] = []
        self.idx = 0
        self.auto = True               # 默认自动跟题开启
        self._pack_key = ""
        self._manual = False           # 手动翻题时暂停自动跳回
        self._ets_shown = False
        self._mem_state: dict = {"ok": False, "reason": "启动中", "ts": 0.0}

        self.root = tk.Tk()
        self.root.title("SJDDADADAD · 内存跟题（纯离线）")
        self.root.geometry("960x640")
        self.root.minsize(720, 460)
        self.root.configure(bg=BG)

        self._style()
        self._build()
        self._keys()

        threading.Thread(target=self._mem_loop, daemon=True).start()
        threading.Thread(target=self._watch_loop, daemon=True).start()

    # ─────────── 内嵌内存读取 ───────────
    def _mem_loop(self):
        """每 0.5 秒读 E听说 内存，结果直接放进程内存（零写盘）"""
        try:
            from felocal import memread
        except Exception as e:
            self._mem_state = {"ok": False, "reason": f"memread 失败: {e}",
                               "ts": time.time()}
            return
        while True:
            try:
                r = memread.probe()
                localpack.set_memory_probe(r)
                self._mem_state = {"ok": bool(r.get("ok")),
                                   "reason": r.get("reason") or "",
                                   "ms": r.get("ms"), "ts": time.time()}
            except Exception as e:
                self._mem_state = {"ok": False, "reason": str(e)[:60],
                                   "ts": time.time()}
            time.sleep(0.5)

    # ─────────── 样式 ───────────
    def _style(self):
        s = ttk.Style()
        try:
            s.theme_use("clam")
        except Exception:
            pass

    def _build(self):
        top = tk.Frame(self.root, bg=BG_HEAD, height=48)
        top.pack(fill="x")
        top.pack_propagate(False)
        tk.Label(top, text="SJDDADADAD", bg=BG_HEAD, fg=FG,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(side="left", padx=14)
        tk.Label(top, text="内存跟题 · 纯离线 · 不登录 · 无题库",
                 bg=BG_HEAD, fg=FG3,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        self.stat = tk.Label(top, text="", bg=BG_HEAD, fg=FG2,
                             font=("Microsoft YaHei UI", 8))
        self.stat.pack(side="right", padx=14)

        bar = tk.Frame(self.root, bg=BG, height=42)
        bar.pack(fill="x", padx=12, pady=(10, 4))
        bar.pack_propagate(False)

        self.auto_btn = tk.Button(
            bar, text="自动跟题：开 (F9)", command=self.toggle_auto,
            bg=PINK, fg="white", activebackground=PINK,
            relief="flat", font=("Microsoft YaHei UI", 9, "bold"),
            padx=12, pady=3, cursor="hand2")
        self.auto_btn.pack(side="left", padx=(0, 6))

        for txt, cmd in (("上一题", lambda: self.step(-1)),
                         ("下一题", lambda: self.step(1))):
            tk.Button(bar, text=txt, command=cmd, bg=BG2, fg=FG,
                      activebackground=PINK_SOFT, relief="flat",
                      font=("Microsoft YaHei UI", 9), padx=12, pady=3,
                      cursor="hand2", highlightthickness=1,
                      highlightbackground=LINE).pack(side="left", padx=3)

        self.mem_lbl = tk.Label(bar, text="", bg=BG, fg=FG3,
                                font=("Microsoft YaHei UI", 8))
        self.mem_lbl.pack(side="right")

        body = tk.Frame(self.root, bg=BG2,
                        highlightthickness=1, highlightbackground=LINE)
        body.pack(fill="both", expand=True, padx=12, pady=(4, 10))

        self.sec_lbl = tk.Label(body, text="", bg=BG2, fg=PINK,
                                font=("Microsoft YaHei UI", 9, "bold"),
                                anchor="w")
        self.sec_lbl.pack(fill="x", padx=16, pady=(14, 4))

        self.stem = tk.Label(body, text="打开 E听说 进入作业，这里自动显示当前题答案",
                             bg=BG2, fg=FG, anchor="w", justify="left",
                             wraplength=880,
                             font=("Microsoft YaHei UI", 12, "bold"))
        self.stem.pack(fill="x", padx=16, pady=(2, 10))

        self.cv = tk.Canvas(body, bg=BG2, highlightthickness=0)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(0, 4))
        self.cv.pack(side="left", fill="both", expand=True)

        self.box = tk.Frame(self.cv, bg=BG2)
        self._win = self.cv.create_window((0, 0), window=self.box, anchor="nw")
        self.box.bind("<Configure>",
                      lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>",
                     lambda e: self.cv.itemconfigure(self._win, width=e.width))
        self.cv.bind("<MouseWheel>",
                     lambda e: self.cv.yview_scroll(int(-e.delta / 120), "units"))

        foot_bar = tk.Frame(self.root, bg=BG_HEAD, height=30)
        foot_bar.pack(fill="x")
        foot_bar.pack_propagate(False)
        self.pos = tk.Label(foot_bar, text="", bg=BG_HEAD, fg=FG,
                            font=("Microsoft YaHei UI", 8, "bold"))
        self.pos.pack(side="left", padx=12)
        self.foot = tk.Label(foot_bar, text="", bg=BG_HEAD, fg=FG2,
                             font=("Microsoft YaHei UI", 8))
        self.foot.pack(side="right", padx=12)

        self.stem.configure(wraplength=900)

    def _keys(self):
        self.root.bind("<F9>", lambda e: self.toggle_auto())
        self.root.bind("<Up>", lambda e: self.step(-1))
        self.root.bind("<Left>", lambda e: self.step(-1))
        self.root.bind("<Down>", lambda e: self.step(1))
        self.root.bind("<Right>", lambda e: self.step(1))
        self.root.bind("<Configure>", self._on_resize)

    def _on_resize(self, e=None):
        try:
            w = max(600, self.root.winfo_width() - 60)
            self.stem.configure(wraplength=w)
        except Exception:
            pass

    # ─────────── 跟题逻辑 ───────────
    def toggle_auto(self):
        self.auto = not self.auto
        self._manual = False
        if self.auto:
            self.auto_btn.configure(bg=PINK, fg="white", text="自动跟题：开 (F9)")
        else:
            self.auto_btn.configure(bg=BG2, fg=FG, text="自动跟题：关 (F9)")

    def step(self, d):
        if not self.questions:
            return
        self._manual = True
        self.idx = max(0, min(self.idx + d, len(self.questions) - 1))
        self._show(self.questions[self.idx])

    def _watch_loop(self):
        """0.5 秒轮询：内存定位当前题 → 读本地资源包显示答案"""
        while True:
            try:
                st = screen_ocr.is_ets_running()
                if st and not self._ets_shown:
                    self._ets_shown = True
                    self.root.after(0, self._pop_front)
                elif not st:
                    self._ets_shown = False

                ms = self._mem_state.get("ms")
                ok = self._mem_state.get("ok")
                reason = self._mem_state.get("reason") or ""
                self.root.after(0, lambda m=ms, o=ok, r=reason:
                                self.mem_lbl.configure(
                                    text=(f"内存命中 · {m}ms" if o
                                          else f"内存：{r or '未检测到当前题'}" )))

                if self.auto and not self._manual:
                    mem = localpack.read_current_qid()
                    eid = str(mem.get("entityId")) if mem and mem.get("entityId") else ""
                    if eid:
                        packs = [p for p in localpack.list_packs()
                                 if str(p["realId"]) == eid]
                        d = localpack.parse_pack(packs[0]["path"]) if packs else None
                        if d and d.get("questions"):
                            qs = d["questions"]
                            try:
                                order = int(mem.get("order") or 1)
                            except (TypeError, ValueError):
                                order = 1
                            sub_idx = order - 1 if 1 <= order <= len(qs) else 0
                            d["subIndex"] = sub_idx
                            d["subTotal"] = len(qs)
                            d["subBy"] = "memory"
                            d["age"] = 0.0
                            self.root.after(0, lambda dd=d:
                                            self._auto_show_pack(dd))
                        else:
                            self.root.after(0, lambda e=eid: self._show_miss(e))
                    else:
                        self.root.after(0, lambda s=st: self._show_idle(s))
            except Exception:
                pass
            time.sleep(0.5)

    def _pop_front(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(1200, lambda: self.root.attributes("-topmost", False))
        except Exception:
            pass

    def _show_miss(self, eid: str):
        """内存拿到了题目 ID，但本地还没有对应资源包——明确提示，不乱显示别的题"""
        self.questions = []
        self.idx = 0
        self._pack_key = ""
        self.sec_lbl.configure(text="")
        for w in self.box.winfo_children():
            w.destroy()
        self.stem.configure(text=f"内存定位到题目 ID：{eid}")
        outer = tk.Frame(self.box, bg=LINE)
        outer.pack(fill="x", padx=(8, 12), pady=16)
        tk.Label(outer,
                 text="本地还没有这道题的离线资源包，或这是词汇训练题型。\n"
                      "普通朗读/选择题请在 E听说 里完整打开一次该题（自动解压资源包）；\n"
                      "词汇训练「一键完成」请使用网页端。",
                 bg=BG2, fg=FG2, anchor="w", justify="left", wraplength=760,
                 font=("Microsoft YaHei UI", 10), padx=16, pady=20).pack(
                     fill="x", padx=1, pady=1)
        self.pos.configure(text="")
        self.foot.configure(text="")

    def _show_idle(self, st: dict):
        self.questions = []
        self.idx = 0
        self._pack_key = ""
        self.sec_lbl.configure(text="")
        for w in self.box.winfo_children():
            w.destroy()

        running = st.get("etsRunning")
        ms = str(self._mem_state.get("reason") or "")
        if not running:
            self.stem.configure(text="E听说 未运行")
            hint = "在 E听说 里进入作业做题页，本窗口会自动读取内存显示答案"
            color = FG3
        else:
            self.stem.configure(text="等待当前题目…")
            if "权限" in ms or "管理员" in ms:
                hint = "读取 E听说 内存需要管理员权限，请右键「以管理员身份运行」本程序"
            else:
                hint = "已进入 E听说，读题后会自动显示答案\n（纯读内存 + 本地资源包，不联网）"
            color = PINK

        outer = tk.Frame(self.box, bg=LINE)
        outer.pack(fill="x", padx=(8, 12), pady=16)
        tk.Label(outer, text=hint, bg=BG2, fg=color, anchor="w",
                 justify="left", wraplength=760,
                 font=("Microsoft YaHei UI", 10), padx=16, pady=20).pack(
                     fill="x", padx=1, pady=1)
        self.pos.configure(text="")
        self.foot.configure(text="")

    def _auto_show_pack(self, d: dict):
        qs = []
        for i, q in enumerate(d.get("questions") or []):
            q = dict(q)
            q["group"] = d.get("group") or ""
            q["typeLabel"] = d.get("typeLabel") or ""
            q["real_id"] = d.get("realId") or ""
            q["ord"] = i + 1
            qs.append(q)
        if not qs:
            return

        sub_idx = d.get("subIndex", -1)
        sub_total = d.get("subTotal", len(qs))
        sub_by = d.get("subBy", "")

        self.questions = qs
        self.idx = max(0, min(sub_idx if sub_idx >= 0 else self.idx, len(qs) - 1))
        self._show(qs[self.idx])

        pos = (f"第 {sub_idx + 1}/{sub_total} 小题" if sub_idx >= 0 and sub_total > 1
               else (f"{sub_total} 小题" if sub_total > 1 else ""))
        self.foot.configure(
            text=f"real_id={d.get('realId')}"
                 + (f" · {pos}" if pos else "")
                 + (" [内存定位]" if sub_by == "memory" else ""))

    # ─────────── 渲染 ───────────
    def _show(self, q: dict):
        self.sec_lbl.configure(
            text=f"{q.get('typeLabel') or ''} · {q.get('group') or ''}")
        stem = (q.get("stem") or "").strip()
        no = (q.get("no") or "").strip()
        kind = (q.get("kind") or "").strip()

        if kind == "read_material" or kind == "read":
            self.stem.configure(text=stem or "朗读材料（按原文发音朗读）")
        else:
            self.stem.configure(
                text=(f"[{no}] " if no else "") + (stem or "(无题干)"))

        for w in self.box.winfo_children():
            w.destroy()

        opts = q.get("options") or []
        ans = q.get("answers") or []

        if kind in ("read_material", "read"):
            if ans:
                for i, a in enumerate(ans, 1):
                    self._row(f"{i}. {a}" if len(ans) > 1 else a, main=True)
            elif q.get("note"):
                self._row(q["note"], dim=True)
        elif opts:
            for o in opts:
                lb = o.get("label") if isinstance(o, dict) else ""
                tx = o.get("text") if isinstance(o, dict) else str(o)
                hit = bool(q.get("correct") and
                           str(lb).upper() == str(q.get("correct")).upper())
                self._row(f"{lb}. {tx}", hit=hit)
            if q.get("correct"):
                self._row(f"✓ 正确答案：{q['correct']}", main=True)
            if (q.get("note") or "").strip():
                self._row(q["note"], dim=True)
        elif ans:
            for i, a in enumerate(ans, 1):
                self._row(f"{i}. {a}" if len(ans) > 1 else a, main=True)
        elif q.get("note"):
            self._row(q["note"], dim=True)
        else:
            self._row("（这题没有文字答案）", dim=True)

        self.pos.configure(text=f"{self.idx + 1} / {len(self.questions)}")
        self.root.after(60, lambda: self.cv.yview_moveto(0))

    def _row(self, text, main=False, hit=False, dim=False):
        bg = "#b4f0d2" if hit else (GOOD_BG if main else BG2)
        fg = GOOD if (main or hit) else (FG3 if dim else FG)
        outer = tk.Frame(self.box, bg=LINE)
        outer.pack(fill="x", padx=(8, 12), pady=2)
        lb = tk.Label(outer, text=text, bg=bg, fg=fg, anchor="w",
                      justify="left", wraplength=820,
                      font=("Microsoft YaHei UI", 10,
                            "bold" if (main or hit) else "normal"),
                      padx=10, pady=6, cursor="hand2")
        lb.pack(fill="x", padx=1, pady=1)
        lb.bind("<Double-Button-1>", lambda e, t=text: self._copy(t))

    def _copy(self, t):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(t)
            self.foot.configure(text="已复制")
        except Exception:
            pass

    def run(self):
        self.root.mainloop()


def _write_pid_file():
    try:
        p = os.path.join(HERE, "data", "desk.pid")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass


if __name__ == "__main__":
    # 顺序很关键：先查单实例 → 再提权 → 再写 pid → 运行窗口
    if _ensure_single_instance():
        if _ensure_admin():
            _write_pid_file()
            App().run()
