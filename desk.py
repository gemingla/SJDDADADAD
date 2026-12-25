# -*- coding: utf-8 -*-
"""
SJDDADADAD 桌面程序 —— 离线题库 + 自动跟题。

三个核心功能：
  1. 打开 E听说 时自动弹出本窗口（后台监控进程）
  2. 只识别 E听说 窗口（按窗口句柄截取，不截全屏）
  3. 自动识别当前在做哪道题，实时显示答案

全程离线：不联网、不占会话，与 E听说 客户端天然共存。

启动：
    python desk.py
    python desk.py --no-watch   不监控 E听说 进程
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

# 打包成 exe 后 __file__ 在临时解压目录里，数据目录要跟着 exe 走
if getattr(sys, "frozen", False):
    HERE = os.path.dirname(os.path.abspath(sys.executable))
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from felocal import bank, localpack, screen_ocr  # noqa: E402

# ── 配色 ──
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
    def __init__(self, watch_ets: bool = True):
        self.hw_list: list[dict] = []
        self.questions: list[dict] = []
        self.idx = 0
        self.auto = False
        self.watch_ets = watch_ets
        self._cand = None
        self._cand_n = 0
        self.hits = 0
        self._ets_shown = False
        self._all_questions: list[dict] = []
        self._mem_state: dict = {"ok": False, "reason": "启动中", "ts": 0.0}
        self._cur_hw_id = None

        # 写 pid 文件，watcher.py 靠它判断本程序是否在跑（零弹窗）
        self._write_pid()

        self.root = tk.Tk()
        self.root.title("SJDDADADAD · e听说答案（离线题库）")
        self.root.geometry("1080x680")
        self.root.minsize(860, 520)
        self.root.configure(bg=BG)

        self._style()
        self._build()
        self._keys()
        self._load_bank()

        # 内嵌内存读取：自己读 E听说 进程内存（需管理员权限），
        # 每 0.5 秒写一次 data/current_qid.json，供 localpack 判定当前题
        if "--no-mem" not in sys.argv:
            threading.Thread(target=self._mem_loop, daemon=True).start()

        if watch_ets:
            threading.Thread(target=self._watch_ets, daemon=True).start()

    # ─────────── 内存读取（内嵌 memwatch） ───────────
    def _mem_loop(self):
        """每 0.5 秒读一次 E听说 内存，原子写入 current_qid.json"""
        try:
            from felocal import memread
        except Exception as e:
            self._mem_state = {"ok": False, "reason": f"memread 加载失败: {e}",
                               "ts": time.time()}
            return
        out = os.path.join(HERE, "data", "current_qid.json")
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
        except Exception:
            pass
        last_key = None
        while True:
            try:
                r = memread.probe()
                key = (r.get("entityId"), r.get("order"), r.get("reason"))
                if key != last_key or r.get("ok"):
                    tmp = out + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(r, f, ensure_ascii=False)
                    os.replace(tmp, out)
                    last_key = key
                self._mem_state = {"ok": bool(r.get("ok")),
                                   "reason": r.get("reason") or "",
                                   "ms": r.get("ms"), "ts": time.time()}
            except Exception as e:
                self._mem_state = {"ok": False, "reason": str(e)[:60],
                                   "ts": time.time()}
            time.sleep(0.5)

    # ─────────── 样式 ───────────
    def _write_pid(self):
        """写 pid 文件，供 watcher.py 判断本程序是否在跑"""
        try:
            p = os.path.join(HERE, "data", "desk.pid")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
        except Exception:
            pass

    def _clear_pid(self):
        try:
            p = os.path.join(HERE, "data", "desk.pid")
            if os.path.exists(p):
                os.remove(p)
        except Exception:
            pass

    def _style(self):
        s = ttk.Style()
        try:
            s.theme_use("clam")
        except Exception:
            pass
        s.configure("Treeview", background=BG2, fieldbackground=BG2,
                    foreground=FG, rowheight=30, borderwidth=0,
                    font=("Microsoft YaHei UI", 9))
        s.configure("Treeview.Heading", background=BG_HEAD, foreground=FG,
                    font=("Microsoft YaHei UI", 9, "bold"), relief="flat")
        s.map("Treeview", background=[("selected", SEL)],
              foreground=[("selected", FG)])

    # ─────────── 布局 ───────────
    def _build(self):
        top = tk.Frame(self.root, bg=BG_HEAD, height=46)
        top.pack(fill="x")
        top.pack_propagate(False)
        tk.Label(top, text="SJDDADADAD", bg=BG_HEAD, fg=FG,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(side="left", padx=14)
        tk.Label(top, text="离线题库 · 不联网 · 不占会话", bg=BG_HEAD, fg=FG3,
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        self.stat = tk.Label(top, text="", bg=BG_HEAD, fg=FG2,
                             font=("Microsoft YaHei UI", 8))
        self.stat.pack(side="right", padx=14)

        bar = tk.Frame(self.root, bg=BG, height=42)
        bar.pack(fill="x", padx=12, pady=(10, 4))
        bar.pack_propagate(False)

        self.search = tk.Entry(bar, font=("Microsoft YaHei UI", 10),
                               bg=BG2, fg=FG3, relief="flat",
                               highlightthickness=1, highlightbackground=LINE,
                               highlightcolor=PINK)
        self.search.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=4)
        self.search.insert(0, "输入题干关键词回车搜索…")
        self.search.bind("<Return>", lambda e: self.do_search())
        self.search.bind("<FocusIn>", self._clear_ph)

        for txt, cmd in (("搜索", self.do_search),
                         ("自动跟题 F9", self.toggle_auto),
                         ("上一题", lambda: self.step(-1)),
                         ("下一题", lambda: self.step(1))):
            b = tk.Button(bar, text=txt, command=cmd, bg=BG2, fg=FG,
                          activebackground=PINK_SOFT, relief="flat",
                          font=("Microsoft YaHei UI", 9), padx=12, pady=3,
                          cursor="hand2", highlightthickness=1,
                          highlightbackground=LINE)
            b.pack(side="left", padx=3)
            if txt.startswith("自动跟题"):
                self.auto_btn = b

        # 词汇训练：同步列表 + 一键完成（选中词汇作业时显示）
        b_sync = tk.Button(bar, text="同步词汇", command=self.sync_vocab_jobs,
                           bg=BG2, fg=FG, activebackground=PINK_SOFT,
                           relief="flat", font=("Microsoft YaHei UI", 9),
                           padx=10, pady=3, cursor="hand2",
                           highlightthickness=1, highlightbackground=LINE)
        b_sync.pack(side="left", padx=(10, 3))
        self.vocab_sync_btn = b_sync

        b_vc = tk.Button(bar, text="一键完成", command=self.do_vocab_complete,
                         bg="#9be8c8", fg="#065f46",
                         activebackground="#7be3be",
                         relief="flat", font=("Microsoft YaHei UI", 9, "bold"),
                         padx=12, pady=3, cursor="hand2")
        self.vocab_btn = b_vc
        # 默认不显示，选中词汇作业时再 pack

        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True, padx=12, pady=(4, 10))

        left = tk.Frame(main, bg=BG2, width=300,
                        highlightthickness=1, highlightbackground=LINE)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text="作业列表", bg=BG_HEAD, fg=FG,
                 font=("Microsoft YaHei UI", 9, "bold"),
                 anchor="w", padx=10, pady=6).pack(fill="x")

        self.tree = ttk.Treeview(left, columns=("st",), show="tree headings",
                                 selectmode="browse")
        self.tree.heading("#0", text="作业名", anchor="w")
        self.tree.heading("st", text="状态", anchor="w")
        self.tree.column("#0", width=205, stretch=True)
        self.tree.column("st", width=62, stretch=False)
        self.tree.pack(fill="both", expand=True, padx=2, pady=2)
        self.tree.bind("<<TreeviewSelect>>", self._on_select_hw)

        right = tk.Frame(main, bg=BG2,
                         highlightthickness=1, highlightbackground=LINE)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))

        self.stem_box = tk.Frame(right, bg=BG2)
        self.stem_box.pack(fill="x", padx=16, pady=(14, 6))
        self.sec_lbl = tk.Label(self.stem_box, text="", bg=BG2, fg=PINK,
                                font=("Microsoft YaHei UI", 8, "bold"), anchor="w")
        self.sec_lbl.pack(fill="x")
        self.stem = tk.Label(self.stem_box, text="从左侧选一份作业",
                             bg=BG2, fg=FG, anchor="w", justify="left",
                             wraplength=700,
                             font=("Microsoft YaHei UI", 11, "bold"))
        self.stem.pack(fill="x", pady=(4, 0))

        tk.Frame(right, bg=LINE, height=1).pack(fill="x", padx=16)

        wrap = tk.Frame(right, bg=BG2)
        wrap.pack(fill="both", expand=True, padx=(10, 0), pady=(6, 0))
        self.cv = tk.Canvas(wrap, bg=BG2, bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.box = tk.Frame(self.cv, bg=BG2)
        self.win = self.cv.create_window((0, 0), window=self.box, anchor="nw")
        self.box.bind("<Configure>",
                      lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>",
                     lambda e: self.cv.itemconfig(self.win, width=e.width))
        for w in (self.cv, self.box):
            w.bind("<MouseWheel>",
                   lambda e: self.cv.yview_scroll(int(-e.delta / 120), "units"))

        foot = tk.Frame(self.root, bg=BG_HEAD, height=30)
        foot.pack(fill="x")
        foot.pack_propagate(False)
        self.foot = tk.Label(foot, text="", bg=BG_HEAD, fg=FG2,
                             font=("Microsoft YaHei UI", 8), anchor="w", padx=14)
        self.foot.pack(side="left")
        self.pos = tk.Label(foot, text="", bg=BG_HEAD, fg=FG2,
                            font=("Consolas", 8), anchor="e", padx=14)
        self.pos.pack(side="right")

    def _clear_ph(self, e):
        if self.search.get() == "输入题干关键词回车搜索…":
            self.search.delete(0, "end")
            self.search.configure(fg=FG)

    def _keys(self):
        self.root.bind("<F9>", lambda e: self.toggle_auto())
        self.root.bind("<Escape>", lambda e: self.toggle_auto() if self.auto else None)
        self.root.bind("<Up>", lambda e: self.step(-1))
        self.root.bind("<Down>", lambda e: self.step(1))
        self.root.bind("<Control-f>", lambda e: self.search.focus_set())

    # ─────────── 题库 ───────────
    def _load_bank(self):
        # ── 主数据源：本地资源包（不联网/不登录/不提权） ──
        try:
            s = localpack.stats()
        except Exception:
            s = {"packs": 0, "sets": 0, "types": {}}

        if s["packs"]:
            self.stat.configure(
                text=f"本地资源包 {s['packs']} 个 · {s['sets']} 份作业")
            self.foot.configure(
                text="本地资源包 · 不联网 · 不登录 · 每 0.5 秒检测题目")
            # 初始状态交给 _watch_ets 线程处理（它会 0.5 秒内刷新）
        else:
            self.stem.configure(text="本地没有资源包")
            self.foot.configure(
                text="先在 E听说 里打开一份作业（它会自动解压资源包）")

        # ── 题库（搜索 + OCR 兜底用） ──
        try:
            bs = bank.stats()
        except Exception:
            bs = {"questions": 0, "homeworks": 0, "sections": 0, "sizeMB": 0}

        # 独立版首次运行：题库为空 → 直接从本地资源包建库（离线/零登录）
        if not bs.get("questions"):
            try:
                from felocal import localbank
                r = localbank.build_from_local()
                if r.get("questions"):
                    bs = bank.stats()
            except Exception:
                pass

        if bs["questions"]:
            self.hw_list = bank.list_homeworks()
            for h in self.hw_list:
                self.tree.insert("", "end", iid=str(h["id"]),
                                 text=h["name"][:40],
                                 values=(h.get("status") or "",))
            c = bank._connect()
            rows = c.execute("""
                SELECT q.*, s.group_name, s.type_label
                FROM question q JOIN section s ON s.real_id=q.real_id
                ORDER BY s.seq, q.ord
            """).fetchall()
            self._all_questions = []
            for r in rows:
                q = bank._row_to_q(r)
                q["group"] = r["group_name"]
                q["typeLabel"] = r["type_label"]
                self._all_questions.append(q)
        else:
            self.foot.configure(
                text="本地资源包可用 · 题库为空（搜索/OCR 兜底不可用）")

    def _on_select_hw(self, e=None):
        sel = self.tree.selection()
        if not sel:
            return
        self._cur_hw_id = str(sel[0])
        c = bank._connect()
        rows = c.execute("""
            SELECT q.*, s.group_name, s.type_label, s.tag
            FROM question q JOIN section s ON s.real_id=q.real_id
            WHERE s.homework_id=?
            ORDER BY s.seq, q.ord
        """, (sel[0],)).fetchall()
        self.questions = []
        is_vocab = False
        for r in rows:
            if str(r["tag"] or "").startswith("vocab_"):
                is_vocab = True
            q = bank._row_to_q(r)
            q["group"] = r["group_name"]
            q["typeLabel"] = r["type_label"]
            self.questions.append(q)
        self.idx = 0
        if is_vocab and not self._cur_hw_id.startswith("local:"):
            self.vocab_btn.pack(side="left", padx=3)
        else:
            self.vocab_btn.pack_forget()
        if self.questions:
            self._show(self.questions[0])
        else:
            self._empty("这份作业没有题目")

    # ─────────── 词汇训练：同步 + 一键完成 ───────────
    def sync_vocab_jobs(self):
        """从服务器拉账号的词汇训练作业进本地题库（不联网状态下给提示）"""
        if getattr(self, "_vocab_syncing", False):
            return
        self._vocab_syncing = True
        self.vocab_sync_btn.configure(state="disabled", text="同步中…")
        self.foot.configure(text="正在从服务器同步词汇训练作业…")

        def work():
            try:
                from felocal import vocab
                r = vocab.sync_to_bank()
            except Exception as e:
                r = {"ok": False, "error": str(e)[:120]}

            def done():
                self._vocab_syncing = False
                self.vocab_sync_btn.configure(state="normal", text="同步词汇")
                if r.get("ok"):
                    self.foot.configure(
                        text=f"✓ 词汇作业同步完成：{r.get('count', 0)} 份已入库")
                    # 刷新左侧列表
                    for item in self.tree.get_children():
                        self.tree.delete(item)
                    for h in bank.list_homeworks():
                        self.tree.insert("", "end", iid=str(h["id"]),
                                         text=h["name"][:40],
                                         values=(h.get("status") or "",))
                else:
                    self.foot.configure(text="同步失败：" + str(r.get("error")))
                    messagebox.showwarning("同步词汇作业",
                                           str(r.get("error") or "同步失败"))
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def do_vocab_complete(self):
        hid = self._cur_hw_id
        if not hid or str(hid).startswith("local:"):
            messagebox.showinfo("一键完成", "请先在左侧列表点击选中一份词汇训练作业。")
            return
        n = len(self.questions)
        if not messagebox.askyesno(
                "词汇训练一键完成",
                f"将把「{self.questions[0].get('typeLabel') if self.questions else '词汇'}」"
                f"这份作业的 {n} 道题全部按正确答案提交。\n\n"
                "无需麦克风、无需先在 E听说 里做，提交后自动回读分数。\n确认开始吗？"):
            return
        self.vocab_btn.configure(state="disabled", text="提交中…")
        self.foot.configure(text="正在提交词汇训练答案…")

        def work():
            try:
                from felocal import vocab
                r = vocab.complete_vocab(str(hid))
            except Exception as e:
                r = {"ok": False, "error": str(e)[:120]}

            def done():
                self.vocab_btn.configure(state="normal", text="一键完成")
                if r.get("ok"):
                    pt = r.get("point")
                    msg = f"已提交 {r.get('count')} 题。\n"
                    if pt is not None:
                        msg += f"得分：{pt} 分\n"
                    if r.get("complete") is not None:
                        msg += f"完成度：{r.get('complete')}%\n"
                    if r.get("skipped"):
                        msg += f"另有 {len(r['skipped'])} 题需朗读跳过。"
                    messagebox.showinfo("一键完成成功", msg.strip())
                    # 更新列表里的分数显示
                    st = "已完成"
                    self.tree.item(str(hid), values=(st,))
                    self.foot.configure(text=f"✓ 一键完成：{pt or ''} 分")
                else:
                    messagebox.showerror("一键完成失败",
                                         str(r.get("error") or "未知错误"))
                    self.foot.configure(text="一键完成失败：" + str(r.get("error")))
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    # ─────────── 渲染 ───────────
    def _empty(self, msg):
        self.stem.configure(text=msg)
        self.sec_lbl.configure(text="")
        for w in self.box.winfo_children():
            w.destroy()
        self.pos.configure(text="")

    def _show(self, q: dict):
        self.sec_lbl.configure(
            text=f"{q.get('typeLabel') or ''} · {q.get('group') or ''}")
        stem = (q.get("stem") or "").strip()
        no = (q.get("no") or "").strip()
        kind = (q.get("kind") or "").strip()

        if kind == "read_material":
            self.stem.configure(text="朗读材料（本题无标准答案，按原文发音朗读）")
        else:
            self.stem.configure(
                text=(f"[{no}] " if no else "") + (stem or "(无题干)"))

        for w in self.box.winfo_children():
            w.destroy()

        opts = q.get("options") or []
        ans = q.get("answers") or []

        if kind == "read_material":
            if ans:
                for i, a in enumerate(ans, 1):
                    self._row(f"{i}. {a}" if len(ans) > 1 else a, dim=True)
            elif q.get("note"):
                self._row(q["note"], dim=True)
            else:
                self._row("（没有原文内容）", dim=True)
        elif opts:
            for o in opts:
                lb = o.get("label") if isinstance(o, dict) else ""
                tx = o.get("text") if isinstance(o, dict) else str(o)
                hit = bool(q.get("correct") and
                           str(lb).upper() == str(q.get("correct")).upper())
                self._row(f"{lb}. {tx}", hit=hit)
            if q.get("correct"):
                self._row(f"✓ 正确答案：{q['correct']}", main=True)
            # 听力材料 / 解析（听录音选答案时靠它理解题目）
            note = (q.get("note") or "").strip()
            if note:
                self._row(note, dim=True)
        elif ans:
            multi = len(ans) > 1
            for i, a in enumerate(ans, 1):
                self._row(f"{i}. {a}" if multi else a, main=(not multi or i <= 3))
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
                      justify="left", wraplength=680,
                      font=("Microsoft YaHei UI", 9,
                            "bold" if (main or hit) else "normal"),
                      padx=10, pady=5, cursor="hand2")
        lb.pack(fill="x", padx=1, pady=1)
        lb.bind("<Double-Button-1>", lambda e, t=text: self._copy(t))

    def _copy(self, t):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(t)
            self.foot.configure(text="已复制")
            self.root.after(1500, self._reset_foot)
        except Exception:
            pass

    def _reset_foot(self):
        self.foot.configure(
            text="本地资源包 · 不联网 · 不登录 · F9 跟题 · Ctrl+F 搜索")

    def step(self, d):
        if not self.questions:
            return
        self.idx = (self.idx + d) % len(self.questions)
        self._show(self.questions[self.idx])

    # ─────────── 搜索 ───────────
    def do_search(self):
        self._cur_hw_id = None
        self.vocab_btn.pack_forget()
        q = self.search.get().strip()
        if not q or q == "输入题干关键词回车搜索…":
            return
        hits = bank.match_by_text(q, limit=20)
        if not hits:
            self._empty(f"没找到含「{q}」的题目")
            return
        self.questions = hits
        self.idx = 0
        self._show(hits[0])
        self.foot.configure(
            text=f"搜索「{q}」→ {len(hits)} 条 · ↑↓ 翻页")

    # ─────────── E听说 进程监控：打开就弹窗 ───────────
    def _watch_ets(self):
        """
        后台监控 E听说 状态 —— 每 0.5 秒刷新一次界面。
        首次检测到 E听说 启动时把窗口提到最前。
        """
        last_key = None
        while True:
            try:
                st = localpack.doing_state()
                key = (st.get("doing"), st.get("etsRunning"),
                       st.get("questionId"), st.get("reason"))

                if key != last_key:
                    last_key = key

                    # E听说 刚出现 → 窗口提到前面
                    if st.get("etsRunning") and not self._ets_shown:
                        self._ets_shown = True
                        self.root.after(0, self._pop_front)

                    if st.get("doing"):
                        d = localpack.parse_doing()
                        if d and d.get("questions"):
                            self.root.after(0, lambda dd=d:
                                            self._auto_show_pack(dd))
                    else:
                        self.root.after(0, lambda s=st: self._show_idle(s))
                        if not st.get("etsRunning"):
                            self._ets_shown = False
            except Exception:
                pass
            time.sleep(0.5)

    def _pop_front(self):
        """把窗口提到最前"""
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(1200, lambda: self.root.attributes("-topmost", False))
        except Exception:
            pass

    # ─────────── 自动跟题（本地资源包，零依赖） ───────────
    def toggle_auto(self):
        self.auto = not self.auto
        if self.auto:
            self._cand = None
            self._cand_n = 0
            self.hits = 0
            self.auto_btn.configure(bg=PINK, fg="white")
            self.foot.configure(text="跟题已开启 · 读本地资源包（不联网/不登录）…")
            threading.Thread(target=self._auto_loop, daemon=True).start()
        else:
            self.auto_btn.configure(bg=BG2, fg=FG)
            self.foot.configure(text="跟题已关闭")

    def _auto_loop(self):
        """
        每 0.5 秒检测一次：
            * 拿不到题目 ID → 明确显示「你并没在做题目」
            * 拿到 → 显示答案
        """
        while self.auto:
            try:
                st = localpack.doing_state()
                if not st["doing"]:
                    self.root.after(0, lambda s=st: self._show_idle(s))
                    time.sleep(0.5)
                    continue

                d = localpack.parse_doing()
                if d and d.get("questions"):
                    key = f"{d['realId']}"
                    if key == self._cand:
                        self._cand_n += 1
                    else:
                        self._cand, self._cand_n = key, 1

                    # 已确认过的题直接显示，不重复等待
                    if self._cand_n < 2 and key != getattr(self, "_shown_key", ""):
                        self.root.after(0, lambda: self.foot.configure(
                            text="确认中…"))
                        time.sleep(0.5)
                        continue

                    self.hits += 1
                    self._shown_key = key
                    self.root.after(0, lambda dd=d: self._auto_show_pack(dd))
                    time.sleep(0.5)
                    continue

                self.root.after(0, lambda: self._show_idle({
                    "doing": False, "etsRunning": True, "questionId": "",
                    "reason": "拿到了题目 ID 但读不出内容 —— 换一题试试"}))
                time.sleep(0.5)
            except Exception as e:
                self.root.after(0, lambda: self.foot.configure(
                    text=f"检测出错: {str(e)[:50]}"))
                time.sleep(0.5)

    def _show_idle(self, st: dict):
        """没在做题 —— 明确提示，不显示旧题"""
        self._cur_hw_id = None
        self.vocab_btn.pack_forget()
        self.questions = []
        self.idx = 0
        self.cur = None

        reason = st.get("reason") or "你并没在做题目"
        running = st.get("etsRunning")
        age = st.get("age")
        qid = st.get("questionId") or ""

        self.sec_lbl.configure(text="")
        for w in self.box.winfo_children():
            w.destroy()

        if not running:
            self.stem.configure(text="E听说 未运行")
            hint = "打开 E听说 并进入作业，本窗口会自动读取内存显示当前题目的答案"
            color = FG3
        elif not qid:
            self.stem.configure(text="你并没在做题目")
            ms = str(self._mem_state.get("reason") or "")
            if "权限" in ms or "管理员" in ms:
                hint = ("读取 E听说 内存需要管理员权限\n"
                        "请关闭本窗口，右键 →「以管理员身份运行」")
            else:
                hint = ("在 E听说 里进入一份作业的做题页，答案会自动出现\n"
                        "（已内嵌内存读取，每 0.5 秒检测一次当前题目）")
            color = PINK
        else:
            self.stem.configure(text="你并没在做题目")
            hint = (f"最后活动的题目 ID: {qid}\n"
                    f"{age:.0f} 秒前 · 回去做题就会自动跟上"
                    if age is not None else "回去做题就会自动跟上")
            color = FG3

        outer = tk.Frame(self.box, bg=LINE)
        outer.pack(fill="x", padx=(8, 12), pady=16)
        tk.Label(outer, text=hint, bg=BG2, fg=color, anchor="w",
                 justify="left", wraplength=640,
                 font=("Microsoft YaHei UI", 10), padx=16, pady=20).pack(
                     fill="x", padx=1, pady=1)

        self.pos.configure(text="")
        self.foot.configure(
            text=f"{reason}" + (f" · {age:.0f} 秒前" if age is not None else ""))

    def _auto_show_pack(self, d: dict):
        """显示本地资源包的内容（按小题索引定位）"""
        self._cur_hw_id = None
        self.vocab_btn.pack_forget()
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

        # 按小题索引定位（audio 判断出来的）
        sub_idx = d.get("subIndex", -1)
        sub_total = d.get("subTotal", len(qs))
        sub_by = d.get("subBy", "")

        self.questions = qs
        self.idx = max(0, min(sub_idx if sub_idx >= 0 else 0, len(qs) - 1))
        self._show(qs[self.idx])

        age = d.get("age", 0)
        if sub_idx >= 0 and sub_total > 1:
            pos = f"第 {sub_idx + 1}/{sub_total} 小题"
        elif sub_total > 1:
            pos = f"{sub_total} 小题（无法判断当前）"
        else:
            pos = ""
        self.foot.configure(
            text=f"✓ real_id={d.get('realId')}"
                 + (f" · {pos}" if pos else "")
                 + f" · {age:.0f} 秒前"
                 + (" [内存定位]" if sub_by == "memory"
                    else " [音频定位]" if sub_by == "audio" else ""))

    def _auto_show(self, q, score):
        self.questions = [q]
        self.idx = 0
        self._show(q)
        self.foot.configure(text=f"✓ 已定位到当前题目 · 置信 {score:.2f}")

    def run(self):
        try:
            self.root.protocol("WM_DELETE_WINDOW", self._on_close)
            self.root.mainloop()
        finally:
            self._clear_pid()

    def _on_close(self):
        self._clear_pid()
        try:
            self.root.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    App(watch_ets="--no-watch" not in sys.argv).run()
