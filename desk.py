# -*- coding: utf-8 -*-
"""
SJDDADADAD 桌面跟题窗口 —— 读内存跟题（普通题 + 词汇练习）。

约定（v2.0.0）：
  * 没有本地题库（不建 bank.db、不建作业列表、不搜索）
  * 没有一键完成（词汇一键完成只在网页端）
  * 绝不自动弹 UAC：由保活拉起或普通权限运行时直接用 CDP 跟普通题；
    用户自己点「内存模式」才提权读取内存（一次 UAC，不循环）
  * 词汇练习：用进程内存扫描出词汇题组答案（纯内存 dict，不写盘），
    再用 CDP 读页面上的选项文字定位当前题 → 显示答案
  * 防闪烁：所有卡片只有在内容变化时才重绘
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

HERE = (os.path.dirname(os.path.abspath(sys.executable))
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from felocal import cdp, localpack, screen_ocr  # noqa: E402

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

WINDOW_TITLE = "SJDDADADAD · 内存跟题（纯离线）"

# 词汇页提取当前页面文本 + 路由
VOCAB_JS = r"""
(function () {
  var hash = location.hash || '';
  var mainText = (document.body ? (document.body.innerText || '') : '').replace(/\u00a0/g, ' ');
  var frameText = '';
  try {
    var fs = document.querySelectorAll('iframe');
    for (var f of fs) {
      if (f.contentDocument && f.contentDocument.body) {
        frameText += '\n' + (f.contentDocument.body.innerText || '');
      }
    }
  } catch (e) {}
  return JSON.stringify({ hash: hash, text: (mainText + '\n' + frameText).slice(0, 8000) });
})()
"""

import re as _re


def _norm(s: str) -> str:
    return _re.sub(r"\s+", " ", (s or "").lower()).strip()


def _other_desk_windows() -> list[int]:
    """列出所有属于其他进程的同标题窗口句柄"""
    u32 = ctypes.windll.user32
    out = []
    W = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_long)

    def cb(h, l):
        n = u32.GetWindowTextLengthW(h)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(h, b, n + 1)
            if b.value == WINDOW_TITLE:
                p = ctypes.c_ulong()
                u32.GetWindowThreadProcessId(h, ctypes.byref(p))
                if p.value and p.value != os.getpid():
                    out.append(h)
        return True
    u32.EnumWindows(W(cb), 0)
    return out


def _ensure_single_instance() -> bool:
    """纯窗口句柄单实例（不用 Mutex，避免句柄持有导致永远 183 的闪退陷阱）"""
    u32 = ctypes.windll.user32
    elevating = "--elevated" in sys.argv
    others = _other_desk_windows()
    if not others:
        return True
    if elevating:
        # 提权交接：通知旧窗口正常关闭，等它窗口真正消失后接管（最多等 6 秒）
        for h in others:
            u32.PostMessageW(h, 0x0010, 0, 0)
        for _ in range(30):
            if not _other_desk_windows():
                return True
            time.sleep(0.2)
        # 超时还没关（旧窗口卡死）则不接管，避免双开
        return False
    # 普通启动：把已有窗口提到最前，自己静默退出（不抢焦点失败的兜底用 ShowWindow）
    for h in others:
        u32.ShowWindow(h, 9)
    return False


def _is_admin() -> bool:
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


class App:
    def __init__(self):
        self.questions: list[dict] = []
        self.idx = 0
        self.auto = True
        self._manual = False
        self._ets_shown = False
        self._render_key = None

        self._mem_state: dict = {"ok": False, "reason": "未启动", "ts": 0.0}
        self._vocab_qs: list[dict] = []
        self._vocab_scan_ts = 0.0
        self._pack_cache: dict = {}

        self._write_pid_file()

        self.root = tk.Tk()
        self.root.title(WINDOW_TITLE)
        self.root.geometry("960x640")
        self.root.minsize(720, 460)
        self.root.configure(bg=BG)

        self._style()
        self._build()
        self._keys()

        threading.Thread(target=self._watch_loop, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _write_pid_file(self):
        try:
            p = os.path.join(HERE, "data", "desk.pid")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
        except Exception:
            pass

    def _on_close(self):
        try:
            p = os.path.join(HERE, "data", "desk.pid")
            if os.path.exists(p):
                os.remove(p)
        except Exception:
            pass
        self.root.destroy()

    # ─────────── 手动提权（仅用户点击触发一次，绝不自动循环） ───────────
    def elevate_manual(self):
        # 优先走已配置的管理员计划任务（零 UAC），否则走一次 ShellExecute runas
        try:
            import subprocess
            r = subprocess.run(
                ["schtasks", "/query", "/tn", "SJDDADADAD_DeskMem"],
                capture_output=True, timeout=4)
            if r.returncode == 0:
                subprocess.Popen(["schtasks", "/run", "/tn", "SJDDADADAD_DeskMem"],
                                 creationflags=0x08000000)
                return
        except Exception:
            pass
        try:
            if getattr(sys, "frozen", False):
                exe, params = sys.executable, "--elevated"
            else:
                pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                exe = pyw if os.path.exists(pyw) else sys.executable
                params = f'"{os.path.abspath(__file__)}" --elevated'
            ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, HERE, 1)
        except Exception:
            pass

    # ─────────── 样式与布局 ───────────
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
        tk.Label(top, text="读内存跟题 · 无题库 · 纯离线",
                 bg=BG_HEAD, fg=FG3,
                 font=("Microsoft YaHei UI", 9)).pack(side="left")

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

        # 只有非管理员才显示提权按钮，绝不自动触发 UAC
        self.elev_btn = None
        if not _is_admin():
            self.elev_btn = tk.Button(
                bar, text="切到内存模式（管理员）", command=self.elevate_manual,
                bg="#e8f5ef", fg=GOOD, activebackground=GOOD_BG,
                relief="flat", font=("Microsoft YaHei UI", 9),
                padx=10, pady=3, cursor="hand2")
            self.elev_btn.pack(side="right", padx=4)

        self.mem_lbl = tk.Label(bar, text="", bg=BG, fg=FG3,
                                font=("Microsoft YaHei UI", 8))
        self.mem_lbl.pack(side="right", padx=8)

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

    # ─────────── 控制 ───────────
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

    # ─────────── 页面读取与匹配 ───────────
    def _read_ets_page(self) -> dict | None:
        """读 E听说 主页面 CDP 文本与路由（只读 DOM，不碰文件 atime）"""
        try:
            if not cdp.probe_port():
                return None
            targets = cdp.list_targets()
        except Exception:
            return None
        for t in targets:
            url = t.get("url") or ""
            if "ets-student-pc-web" not in url and "index.html" not in url:
                continue
            try:
                val, _ = cdp.eval_js(t.get("webSocketDebuggerUrl", ""),
                                     VOCAB_JS, timeout=2.0)
                if val:
                    return json.loads(val)
            except Exception:
                continue
        # 兜底：任意能读到的 target
        for t in targets:
            try:
                val, _ = cdp.eval_js(t.get("webSocketDebuggerUrl", ""),
                                     VOCAB_JS, timeout=2.0)
                if val:
                    return json.loads(val)
            except Exception:
                continue
        return None

    def _cached_pack(self, p: dict):
        path = p["path"]
        ent = self._pack_cache.get(path)
        if ent and ent[0] == p.get("mtime"):
            return ent[1]
        d = localpack.parse_pack(path)
        self._pack_cache[path] = (p.get("mtime"), d)
        return d

    def _match_local_by_screen(self, page_hash: str, page_text: str):
        """
        严格按页面真实出现的文字匹配本地资源包：
        绝不使用文件 atime，也绝不使用内存旧日志里的 entity_id。
        首页/列表页或非做题路由直接返回 None。
        """
        h = (page_hash or "").lower()
        if any(bad in h for bad in ("main/home", "homeworklist", "main/user", "login")):
            return None
        page_norm = _norm(page_text)
        if len(page_norm) < 20:
            return None

        # 优先限定在当前 set_id（如果 URL 或页面参数带 set_id）
        packs = localpack.list_packs()
        ms = _re.search(r"set_id=(\d+)", page_hash or "")
        if ms:
            sid = ms.group(1)
            same = [p for p in packs if str(p["setId"]) == sid]
            if same:
                packs = same

        best = None
        best_score = 0
        for p in packs:
            d = self._cached_pack(p)
            if not d or not d.get("questions"):
                continue
            hits = 0
            sub_idx = -1
            qs = d["questions"]
            for i, q in enumerate(qs):
                stems_hit = False
                st = _norm(q.get("stem") or "")
                # 排除「短文朗读（本题无标准答案…）」这类通用样板题干
                if (len(st) >= 12 and "本题无标准答案" not in st
                        and "无标准答案" not in st and st in page_norm):
                    hits += 2
                    stems_hit = True
                # 答案文本（朗读原文/答案句子）逐句全文匹配
                for a in (q.get("answers") or []):
                    na = _norm(a)
                    if len(na) >= 15 and na in page_norm:
                        hits += 2
                        stems_hit = True
                # passage 整段/片段匹配（朗读短文首句常在 passage 里）
                pas = _norm(d.get("passage") or "")
                if len(pas) >= 25 and pas[:50] in page_norm:
                    hits += 3
                    stems_hit = True
                # 选项匹配（选择题每题 4 个选项在屏幕上）
                opts = q.get("options") or []
                ohit = sum(1 for o in opts if len(_norm(o.get("text") or "")) >= 4
                           and _norm(o.get("text") or "") in page_norm)
                if ohit >= 2:
                    hits += ohit
                    stems_hit = True
                # 记录当前屏上最像的小题索引（多个命中时取最后匹配到的）
                if stems_hit:
                    sub_idx = i
            if hits > best_score and hits >= 2:
                best_score = hits
                best = (d, sub_idx)

        if not best:
            return None
        d, sub_idx = best
        out = dict(d)
        qs = out.get("questions") or []
        out["subIndex"] = sub_idx if 0 <= sub_idx < len(qs) else 0
        out["subTotal"] = len(qs)
        out["subBy"] = "screen"
        out["age"] = 0.0
        return out

    def _match_vocab_q(self, page_text: str) -> dict | None:
        """用页面上的选项文字和单词匹配当前题"""
        best = None
        best_score = 0
        for q in self._vocab_qs:
            try:
                opts = json.loads(q.get("option") or "[]")
            except Exception:
                continue
            hit_opts = sum(1 for o in opts
                           if o.get("option_value")
                           and str(o.get("option_value")) in page_text)
            content = str(q.get("content") or "")
            has_word = content and content in page_text
            score = hit_opts * 3 + (2 if has_word else 0)
            if score > best_score and (hit_opts >= 2 or (has_word and hit_opts >= 1)):
                best_score = score
                best = q
        return best

    def _vocab_to_pack(self, q: dict, page_text: str) -> dict:
        """把内存里的词汇题转成界面可渲染的 pack dict"""
        opts = []
        try:
            opts = json.loads(q.get("option") or "[]")
        except Exception:
            pass
        answers = []
        ans = str(q.get("answer") or "")
        correct = ans
        for o in opts:
            if str(o.get("option_name", "")).upper() == ans.upper():
                answers = [f"{ans}. {o.get('option_value')}"]
                break
        if not answers:
            answers = [str(q.get("translate") or ans)]
        return {
            "realId": str(q.get("content") or ""),
            "group": "词汇训练",
            "typeLabel": q.get("type_name") or "词汇",
            "subIndex": 0,
            "subTotal": 1,
            "subBy": "memory",
            "questions": [{
                "no": "",
                "stem": f"{q.get('content') or ''}  {q.get('phonics') or ''}".strip(),
                "kind": "choice" if opts else "fill",
                "options": [{"label": o.get("option_name"), "text": o.get("option_value")}
                            for o in opts],
                "correct": correct,
                "answers": answers,
                "answerCount": len(answers),
                "note": f"释义：{q.get('translate') or ''}",
            }],
        }

    # ─────────── 主轮询（纯读状态，零弹窗，不重复重绘） ───────────
    def _watch_loop(self):
        last_vocab_scan = 0.0
        while True:
            try:
                running = screen_ocr.is_ets_running()
                if running and not self._ets_shown:
                    self._ets_shown = True
                    self.root.after(0, self._pop_front)
                elif not running:
                    self._ets_shown = False

                adm = _is_admin()
                st_txt = ("内存模式（管理员）" if adm else "普通权限（文本跟题）")
                self.root.after(0, lambda t=st_txt: self.mem_lbl.configure(text=t))

                if not (self.auto and not self._manual):
                    time.sleep(0.4)
                    continue

                page = self._read_ets_page()
                if page is None:
                    self.root.after(0, lambda r=running: self._show_idle(
                        r, sub_hint="CDP 未连上 E听说 页面"))
                    time.sleep(0.5)
                    continue

                phash = page.get("hash") or ""
                text = page.get("text") or ""
                is_vocab = (
                    "homeworkwordquestion" in phash.lower() or
                    (("英译中" in text or "中译英" in text or "听音选词" in text)
                     and _re.search(r"\d+\s*/\s*\d+", text[:120]) is not None)
                )

                # 1) 词汇做题页：纯内存扫描题组 + 当前页选项匹配
                if is_vocab:
                    if adm and time.time() - last_vocab_scan > 3.5:
                        last_vocab_scan = time.time()
                        try:
                            from felocal import memread
                            found = memread.scan_vocab_questions(max_seconds=3.0)
                            if found:
                                self._vocab_qs = found
                        except Exception:
                            pass
                    q = self._match_vocab_q(text)
                    if q:
                        pd = self._vocab_to_pack(q, text)
                        self.root.after(0, lambda dd=pd:
                                        self._auto_show_pack(dd))
                    else:
                        hint = ("内存中未扫到本题组（请点右上角切到内存模式）"
                                if not adm else
                                f"已读内存 {len(self._vocab_qs)} 题，正在匹配当前词…")
                        self.root.after(0, lambda h=hint:
                                        self._show_idle(None, sub_hint=h))
                    time.sleep(0.4)
                    continue

                # 2) 普通题：严格按屏幕文字匹配资源包（首页/atime 绝不触发）
                d = self._match_local_by_screen(phash, text)
                if d and d.get("questions"):
                    self.root.after(0, lambda dd=d: self._auto_show_pack(dd))
                else:
                    self.root.after(0, lambda r=running:
                                    self._show_idle(r, sub_hint="未在答题页（当前页没有匹配的题目文字）"))
            except Exception:
                pass
            time.sleep(0.45)

    def _pop_front(self):
        try:
            self.root.deiconify()
            self.root.lift()
        except Exception:
            pass

    # ─────────── 渲染（带状态缓存，绝不闪烁） ───────────
    def _clear_box(self):
        for w in self.box.winfo_children():
            w.destroy()

    def _show_idle(self, running=None, sub_hint=""):
        key = ("idle", running, sub_hint)
        if self._render_key == key:
            return
        self._render_key = key
        self.questions = []
        self.idx = 0
        self.sec_lbl.configure(text="")
        self._clear_box()

        if running is None:
            running = screen_ocr.is_ets_running()
        if not running:
            title = "E听说 未运行"
            hint = "在 E听说 里进入作业做题页，这里自动显示答案"
            color = FG3
        else:
            title = "等待当前题目…"
            hint = sub_hint or "正在识别当前题目与题型…"
            color = PINK
        self.stem.configure(text=title)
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
        self.questions = qs
        sub_idx = d.get("subIndex", -1)
        self.idx = max(0, min(sub_idx if sub_idx >= 0 else self.idx, len(qs) - 1))
        self._show(qs[self.idx])

        sub_total = d.get("subTotal", len(qs))
        sub_by = d.get("subBy", "")
        pos = (f"第 {sub_idx + 1}/{sub_total} 小题" if sub_idx >= 0 and sub_total > 1
               else (f"{sub_total} 小题" if sub_total > 1 else ""))
        self.foot.configure(
            text=f"real_id={d.get('realId')}"
                 + (f" · {pos}" if pos else "")
                 + (" [内存]" if sub_by == "memory" else ""))

    def _show(self, q: dict):
        opts = q.get("options") or []
        ans = q.get("answers") or []
        kind = (q.get("kind") or "").strip()
        key = ("q", q.get("stem"), q.get("note"), q.get("correct"),
               tuple((o.get("label"), o.get("text")) if isinstance(o, dict) else ("", str(o))
                     for o in opts),
               tuple(ans), self.idx, len(self.questions))
        self.pos.configure(text=f"{self.idx + 1} / {len(self.questions)}")
        if self._render_key == key:
            return
        self._render_key = key

        self.sec_lbl.configure(
            text=f"{q.get('typeLabel') or ''} · {q.get('group') or ''}")
        stem = (q.get("stem") or "").strip()
        no = (q.get("no") or "").strip()

        if kind in ("read_material", "read"):
            self.stem.configure(text=stem or "朗读材料（按原文发音朗读）")
        else:
            self.stem.configure(
                text=(f"[{no}] " if no else "") + (stem or "(无题干)"))

        self._clear_box()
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


if __name__ == "__main__":
    if _ensure_single_instance():
        App().run()
