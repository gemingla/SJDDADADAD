# -*- coding: utf-8 -*-
"""
SJDDADADAD 本地服务 —— 只监听 127.0.0.1，纯本机自用。

去掉的官方东西：
  * membership_required / minMemberLevel 会员墙
  * api.lastudio.cc OAuth 与 LastStudio 账号中心
  * isKillSwitchOn 远程停运开关
  * 人机验证准入令牌、答案复制/导出收费

加的东西：
  * 畅言网页登录（绕开 /user/login 的 1013 风控）
  * 答案多版本排序、听力原文、导出 TXT、深链接
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))     # .../FeLocal
ROOT = HERE
sys.path.insert(0, ROOT)

from felocal import (changyan, localpack, protocol, screen_ocr,  # noqa: E402
                     service, store)

PORT = int(os.environ.get("FELOCAL_PORT", "8770"))
WEB_DIR = os.path.join(ROOT, "web")

# 串行化所有会改全局状态的操作
_op_lock = threading.Lock()


# ─────────────────── 悬浮窗数据组装 ───────────────────
def _build_overlay(payload: dict) -> dict:
    """
    把 parse 结果摊平成「题目线性列表」，悬浮窗靠 index 翻页。
    只保留悬浮窗需要展示的字段，避免状态太大。
    """
    items: list[dict] = []
    for sec in payload.get("sections") or []:
        if sec.get("error"):
            continue
        label = sec.get("typeLabel") or sec.get("group") or ""
        for q in sec.get("questions") or []:
            if not (q.get("stem") or q.get("answers") or q.get("options")):
                continue
            items.append({
                "sec": label,
                "no": q.get("no") or "",
                "stem": q.get("stem") or "",
                "kind": q.get("kind") or "",
                "note": q.get("note") or "",
                "answers": q.get("answers") or [],
                "options": q.get("options") or [],
                "correct": q.get("correct") or "",
            })
    return {
        "sig": f"{payload.get('name','')}#{len(items)}#{int(time.time()*1000)}",
        "homework": payload.get("name") or "",
        "items": items,
        "index": 0,
    }


def _select_overlay(data: dict) -> dict:
    ov = store.get_overlay()
    if not ov:
        return {"ok": False, "error": "还没有解析任何作业"}
    items = ov.get("items") or []
    if not items:
        return {"ok": False, "error": "当前作业没有题目"}
    idx = int(data.get("index", 0) or 0)
    idx = max(0, min(idx, len(items) - 1))
    ov["index"] = idx
    # 换 index 也要让 sig 变化，否则悬浮窗不刷新
    ov["sig"] = (ov.get("sig", "").split("@")[0]
                 + f"@{idx}@{int(time.time()*1000)}") if ov.get("sig") else \
                f"sel@{idx}@{int(time.time()*1000)}"
    store.set_overlay(ov)
    return {"ok": True, "index": idx, "total": len(items)}


def _scan_and_follow(force: bool = False) -> dict:
    """
    扫一次屏幕 → OCR → 匹配 → 推进悬浮窗 index。

    节流：距上次扫描不足 interval 秒且非 force，直接返回上次结果。
    防抖：新匹配要连续 2 次命中同一题才切，避免 OCR 抖动导致乱跳。
    """
    f = store.get_follow()
    if not f.get("running") and not force:
        return {"ok": False, "error": "未在跟随状态"}

    now = time.time()
    interval = float(f.get("interval") or 2.5)
    if not force and now - float(f.get("lastAt") or 0) < interval:
        return {"ok": True, "skipped": True, "index": f.get("lastIndex", -1)}

    ov = store.get_overlay()
    items = ov.get("items") or []
    if not items:
        return {"ok": False, "error": "没有题目"}

    r = screen_ocr.scan_once(items, float(f.get("threshold") or 0.42))
    store.set_follow(lastAt=now, lastScore=r.get("score", 0),
                     error="" if r.get("ok") else r.get("error", ""))

    if not r.get("ok"):
        store.set_follow(misses=int(f.get("misses", 0)) + 1)
        return {"ok": False, "reason": r.get("error") or "未匹配", **r}

    idx = int(r["index"])
    prev = int(f.get("lastIndex", -1))

    # 防抖：换新题要连续确认
    cand = f.get("candidate")
    count = int(f.get("candidateCount", 0))
    if idx != prev:
        if cand == idx:
            count += 1
        else:
            cand, count = idx, 1
        store.set_follow(candidate=cand, candidateCount=count)
        if count < 2:
            return {"ok": True, "pending": True, "index": prev,
                    "candidate": idx, "score": r.get("score")}

    store.set_follow(lastIndex=idx, candidate=None, candidateCount=0,
                     hits=int(f.get("hits", 0)) + 1)

    if idx != ov.get("index"):
        ov["index"] = idx
        ov["sig"] = (str(ov.get("sig", "")).split("@")[0]
                     + f"@auto{idx}@{int(time.time()*1000)}")
        store.set_overlay(ov)

    return {"ok": True, "index": idx, "score": r.get("score"),
            "matched": r.get("matched"), "window": r.get("window")}


# ─────────────────────── 网页查看器 ───────────────────────
def _local_view(data: dict) -> dict:
    """
    免登录查看器：列出本地资源包，可按作业(set_id)或单个包查看。

    不需要登录、不需要联网 —— 同学也能直接打开看。
    """
    set_id = str(data.get("setId") or "").strip()
    real_id = str(data.get("realId") or "").strip()

    packs = localpack.list_packs()

    # 单个包
    if real_id:
        p = next((x for x in packs if x["realId"] == real_id), None)
        if not p:
            return {"ok": False, "error": f"没有 real_id={real_id} 的资源包"}
        d = localpack.parse_pack(p["path"])
        if not d:
            return {"ok": False, "error": "资源包读取失败"}
        return {"ok": True, "mode": "pack", "pack": d}

    # 整份作业
    if set_id:
        ps = [x for x in packs if x["setId"] == set_id]
        if not ps:
            return {"ok": False, "error": f"没有 set_id={set_id} 的作业"}
        ps.sort(key=lambda x: int(x["realId"]) if x["realId"].isdigit() else 0)
        sections = []
        for p in ps:
            d = localpack.parse_pack(p["path"])
            if d:
                sections.append(d)
        return {"ok": True, "mode": "set", "setId": set_id,
                "sections": sections, "count": len(sections)}

    # 作业列表
    by_set = localpack.packs_by_set()
    sets = []
    for sid, ps in by_set.items():
        ps.sort(key=lambda x: int(x["realId"]) if x["realId"].isdigit() else 0)
        first = localpack.parse_pack(ps[0]["path"]) if ps else None
        # 预览：优先英文正文，跳过说明性文字
        preview = ""
        if first:
            # 1) passage 最真实（朗读题的原文都在这）
            if first.get("passage"):
                for ln in str(first["passage"]).split("\n"):
                    ln = ln.strip()
                    if len(ln) >= 10:
                        preview = ln[:64]
                        break

            # 2) passage 没有 → 找答案里的正文
            if not preview:
                for q in (first.get("questions") or []):
                    for cand in (q.get("answers") or []):
                        cand = str(cand).strip()
                        if len(cand) >= 10:
                            preview = cand[:64]
                            break
                    if preview:
                        break
        sets.append({
            "setId": sid,
            "packs": len(ps),
            "typeLabel": (first or {}).get("typeLabel") or "",
            "group": (first or {}).get("group") or "",
            "preview": preview,
            "realIds": [p["realId"] for p in ps],
        })
    sets.sort(key=lambda x: x["setId"], reverse=True)
    return {"ok": True, "mode": "list", "sets": sets,
            "stats": localpack.stats()}


def _local_share(data: dict) -> dict:
    """把一份作业导出成独立 HTML，可直接发给同学（不需要装任何东西）"""
    set_id = str(data.get("setId") or "").strip()
    real_id = str(data.get("realId") or "").strip()

    packs = localpack.list_packs()
    if real_id:
        ps = [x for x in packs if x["realId"] == real_id]
    elif set_id:
        ps = [x for x in packs if x["setId"] == set_id]
    else:
        return {"ok": False, "error": "缺少 setId 或 realId"}
    if not ps:
        return {"ok": False, "error": "没有对应的资源包"}

    ps.sort(key=lambda x: int(x["realId"]) if x["realId"].isdigit() else 0)
    sections = [d for d in (localpack.parse_pack(p["path"]) for p in ps) if d]
    if not sections:
        return {"ok": False, "error": "资源包解析失败"}

    title = data.get("title") or f"e听说答案 · {set_id or real_id}"
    html = _render_share(title, sections)

    out_dir = os.path.join(ROOT, "export")
    os.makedirs(out_dir, exist_ok=True)
    safe = "".join(c for c in (set_id or real_id) if c.isalnum()) or "share"
    fname = f"ets_answers_{safe}.html"
    fpath = os.path.join(out_dir, fname)
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(html)

    return {"ok": True, "file": fpath, "name": fname,
            "sizeKB": round(len(html.encode("utf-8")) / 1024, 1),
            "url": f"/share/{fname}"}


def _render_share(title: str, sections: list) -> str:
    """生成独立 HTML（内联样式，可离线打开）"""
    import html as _h
    parts = []
    for s in sections:
        parts.append(f'<section class="sec"><h2>{_h.escape(s.get("typeLabel") or "")}'
                     f' <small>{_h.escape(s.get("group") or "")}</small></h2>')
        for q in (s.get("questions") or []):
            no = f'[{_h.escape(str(q.get("no")))}] ' if q.get("no") else ""
            parts.append(f'<div class="q"><div class="stem">{no}'
                         f'{_h.escape(q.get("stem") or "(无题干)")}</div>')
            opts = q.get("options") or []
            ans = q.get("answers") or []
            if opts:
                parts.append('<ol class="opts">')
                for o in opts:
                    hit = (q.get("correct") and
                           str(o.get("label", "")).upper() ==
                           str(q.get("correct")).upper())
                    parts.append(
                        f'<li class="opt{" hit" if hit else ""}">'
                        f'<b>{_h.escape(str(o.get("label") or ""))}.</b> '
                        f'{_h.escape(str(o.get("text") or ""))}</li>')
                parts.append('</ol>')
                if q.get("correct"):
                    parts.append(f'<div class="ans">✓ 正确答案：'
                                 f'{_h.escape(str(q["correct"]))}</div>')
            elif ans:
                parts.append('<div class="ans">')
                for i, a in enumerate(ans, 1):
                    parts.append(f'<div class="ai">'
                                 + (f'<b>{i}.</b> ' if len(ans) > 1 else "")
                                 + f'{_h.escape(str(a))}</div>')
                parts.append('</div>')
            elif q.get("note"):
                parts.append(f'<div class="note">{_h.escape(str(q["note"]))}</div>')
            parts.append('</div>')
        parts.append('</section>')

    body = "\n".join(parts)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_h.escape(title)}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;padding:24px 16px 60px;
  font:15px/1.7 "Microsoft YaHei UI","PingFang SC",system-ui,sans-serif;
  color:#1f1226;background:linear-gradient(160deg,#fff5fa,#f3f6ff 60%,#eef9f4)}}
.wrap{{max-width:820px;margin:0 auto}}
h1{{font-size:22px;margin:0 0 6px}}
.meta{{color:#8b7a94;font-size:13px;margin-bottom:22px}}
.sec{{background:rgba(255,255,255,.82);border:1px solid #f0d3e2;
  border-radius:16px;padding:18px 20px;margin-bottom:18px;
  box-shadow:0 4px 20px rgba(232,74,134,.07)}}
.sec h2{{font-size:16px;margin:0 0 14px;color:#e84a86}}
.sec h2 small{{color:#8b7a94;font-weight:400;font-size:12px;margin-left:6px}}
.q{{padding:12px 0;border-top:1px dashed #f0d3e2}}
.q:first-of-type{{border-top:0}}
.stem{{font-weight:600;margin-bottom:8px}}
.opts{{list-style:none;padding:0;margin:0 0 8px}}
.opt{{padding:8px 12px;border-radius:10px;margin-bottom:5px;
  background:#fff;border:1px solid #f0d3e2}}
.opt.hit{{background:#d4f7e6;border-color:#9fe0bf;color:#065f42;font-weight:600}}
.ans{{margin-top:6px}}
.ai{{padding:8px 12px;border-radius:10px;margin-bottom:5px;
  background:#e9fbf1;border-left:3px solid #57c98d}}
.note{{color:#6b5a75;font-size:14px;white-space:pre-wrap}}
footer{{text-align:center;color:#b9a8c2;font-size:12px;margin-top:26px}}
@media print{{body{{background:#fff}}.sec{{box-shadow:none;break-inside:avoid}}}}
</style></head><body><div class="wrap">
<h1>{_h.escape(title)}</h1>
<div class="meta">{len(sections)} 个题型 · 共 {sum(len(s.get("questions") or []) for s in sections)} 题</div>
{body}
<footer>SJDDADADAD · e听说答案查看器</footer>
</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "FeLocal/2.0"
    protocol_version = "HTTP/1.1"

    # ---------- 基础 ----------
    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str,
              extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _serve_media(self, rel: str):
        """
        资源包里的素材（mp3 / jpg），支持 Range 以便拖进度条。

        真实路径是 <cache>/unzip/<tag>/material/<file>，
        也兼容个别包里素材直接放在 <tag>/ 下的情况。
        """
        rel = urllib.parse.unquote(rel)
        parts = rel.split("/", 1)
        if len(parts) != 2:
            self._json({"ok": False, "error": "bad media path"}, 400)
            return
        tag, filename = parts
        # 只允许纯名字，防穿越
        if not tag or "/" in filename or ".." in filename or ".." in tag:
            self._json({"ok": False, "error": "bad media path"}, 400)
            return

        base = os.path.join(store.CACHE_DIR, "unzip", tag)
        candidates = [
            os.path.join(base, "material", filename),
            os.path.join(base, filename),
        ]
        full = next((c for c in candidates if os.path.isfile(c)), None)
        if not full:
            self._json({"ok": False, "error": "media not found"}, 404)
            return

        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        size = os.path.getsize(full)

        # --- Range 支持 ---
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        status = 200
        if rng and rng.startswith("bytes="):
            try:
                spec = rng[len("bytes="):].split(",")[0]
                a, _, b = spec.partition("-")
                if a:
                    start = int(a)
                if b:
                    end = int(b)
                elif a:
                    end = size - 1
                start = max(0, min(start, size - 1))
                end = max(start, min(end, size - 1))
                status = 206
            except Exception:
                start, end, status = 0, size - 1, 200

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "max-age=86400")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(full, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ---------- 静态 ----------
    def _serve_static(self, rel: str):
        rel = rel.lstrip("/") or "index.html"
        # 防目录穿越
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(os.path.normpath(WEB_DIR)):
            self._json({"ok": False, "error": "forbidden"}, 403)
            return
        if not os.path.isfile(full):
            self._json({"ok": False, "error": "not found"}, 404)
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def _serve_share(self, name: str):
        """服务 export/ 目录下的分享页（免登录）"""
        name = os.path.basename(name)
        full = os.path.join(ROOT, "export", name)
        if not os.path.isfile(full):
            self._json({"ok": False, "error": "分享页不存在"}, 404)
            return
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # ---------- GET ----------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)

        if path in ("/", "/index.html"):
            self._serve_static("index.html")
            return

        if path == "/api/state":
            st = store.load()
            ds = localpack.doing_state()
            self._json({
                "ok": True,
                "loggedIn": bool(st.get("token")),
                "account": st.get("selected_ecard_name") or "",
                "phone": st.get("phone") or "",
                "hasPassword": bool(st.get("password")),
                # 查看器不需要登录
                "localPacks": localpack.stats().get("packs", 0),
                # 前端据此判断是否在做题
                "etsRunning": ds.get("etsRunning", False),
                "doing": ds.get("doing", False),
                "questionId": ds.get("questionId", ""),
                "age": ds.get("age"),
                "reason": ds.get("reason", ""),
            })
            return

        # 分享页：直接打开某个包（免登录）
        if path.startswith("/share/"):
            rid = path[len("/share/"):].strip("/")
            self._serve_share(rid)
            return

        if path == "/api/export":
            name = (qs.get("name") or [""])[0]
            hid = (qs.get("id") or [""])[0]
            if not name and not hid:
                self._json({"ok": False, "error": "缺少 name"}, 400)
                return
            with _op_lock:
                payload = service.parse_homework(name, homework_id=hid)
            if not payload.get("ok"):
                self._json(payload)
                return
            txt = service.to_text(payload)
            fn = urllib.parse.quote(name + ".txt")
            self._send(200, txt.encode("utf-8"), "text/plain; charset=utf-8", {
                "Content-Disposition": f"attachment; filename*=UTF-8''{fn}"
            })
            return

        if path == "/api/changyan/status":
            self._json(changyan.session_status())
            return

        # 悬浮窗轮询：当前选中的题目
        if path == "/api/overlay":
            ov = store.get_overlay()
            if not ov:
                self._json({"ok": False, "empty": True})
            else:
                # 记一笔「有客户端在拉」，用于探活
                ov["_pulledAt"] = time.time()
                store.set_overlay(ov)
                self._json({"ok": True, **ov})
            return

        # 资源包里的音频/图片：/media/<tag>/<filename>
        if path.startswith("/media/"):
            self._serve_media(path[len("/media/"):])
            return

        self._serve_static(path)

    # ---------- POST ----------
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        if not path.startswith("/api/"):
            self._json({"ok": False, "error": "not found"}, 404)
            return

        data = self._read_json()

        try:
            # ---- 密码登录 ----
            if path == "/api/login":
                phone = str(data.get("phone") or "").strip()
                pwd = str(data.get("password") or "")
                if not phone or not pwd:
                    self._json({"ok": False, "error": "手机号和密码都要填"})
                    return
                with _op_lock:
                    r = service.login_password(phone, pwd)
                self._json(r)
                return

            # ---- 畅言网页登录 ----
            if path == "/api/changyan/start":
                with _op_lock:
                    r = changyan.start_session(
                        headless=bool(data.get("headless", False)),
                        phone=str(data.get("phone") or ""),
                        password=str(data.get("password") or ""),
                    )
                self._json(r)
                return

            if path == "/api/changyan/poll":
                r = changyan.poll_session()
                if r.get("ok"):
                    # 拿到凭据立刻关掉浏览器
                    changyan.close_session()
                    with _op_lock:
                        r = service.login_changyan(r["uid"], r["captchaResult"])
                self._json(r)
                return

            if path == "/api/changyan/close":
                self._json(changyan.close_session())
                return

            # ---- 账号 ----
            if path == "/api/select":
                with _op_lock:
                    r = service.select_account(int(data.get("index", 0)))
                self._json(r)
                return

            # ---- 作业 ----
            if path == "/api/homeworks":
                scope = str(data.get("scope") or "todo")
                if scope not in ("todo", "done", "all"):
                    scope = "todo"
                with _op_lock:
                    r = service.list_homeworks(scope)
                self._json(r)
                return

            if path == "/api/parse":
                name = str(data.get("name") or "")
                hid = str(data.get("id") or "")
                if not name and not hid:
                    self._json({"ok": False, "error": "缺少作业名"})
                    return
                with _op_lock:
                    r = service.parse_homework(
                        name, cache_bust=bool(data.get("refresh")), homework_id=hid
                    )
                # 解析完成后把题目摊平推给悬浮窗
                if r.get("ok"):
                    try:
                        store.set_overlay(_build_overlay(r))
                    except Exception:
                        pass
                self._json(r)
                return

            if path == "/api/vocab/complete":
                # 词汇训练一键完成（纯选择题/拼写，走 score-sync）
                hid = str(data.get("id") or "").strip()
                if not hid:
                    self._json({"ok": False, "error": "缺少作业 ID"})
                    return
                try:
                    from felocal import vocab
                    with _op_lock:
                        r = vocab.complete_vocab(hid)
                    self._json(r)
                except Exception as e:
                    self._json({"ok": False, "error": f"{type(e).__name__}: {e}"})
                return

            if path == "/api/quickclear":
                # 快速清理 —— 仅跟读评分题型
                hid = str(data.get("id") or "").strip()
                target = float(data.get("score") or 4.25)
                if not hid:
                    self._json({"ok": False, "error": "缺少作业 ID"})
                    return
                try:
                    from felocal import autoclear
                    with _op_lock:
                        r = autoclear.quick_clear(hid, target)
                    self._json(r)
                except Exception as e:
                    self._json({"ok": False, "error": f"{type(e).__name__}: {e}"})
                return

            if path == "/api/quickclear/status":
                # 模板捕获状态 + 服务器作答记录检测
                try:
                    from felocal import autoclear
                    st = autoclear.capture_status()
                    hid = str(data.get("id") or "")
                    st["has_template"] = bool(autoclear.load_template(hid))
                    has_score = False
                    if hid:
                        # 刷新 token 后查服务器 score
                        sdata = store.load()
                        lp = dict(protocol.BASE_PARAMS)
                        lp.update({"phone": sdata.get("phone"),
                                   "password": sdata.get("password"),
                                   "device_code": sdata.get("device_code"),
                                   "device_name": protocol.DEFAULT_DEVICE_NAME,
                                   "version": protocol.DEFAULT_VERSION})
                        try:
                            lr = protocol.api("user/login", lp)
                            lb = lr.get("body") or {}
                            if isinstance(lb, list):
                                lb = lb[0] if lb else {}
                            tk = lb.get("token") if isinstance(lb, dict) else None
                            if tk:
                                sdata["token"] = tk
                                store.save(sdata)
                                pair = autoclear.fetch_score_pair(tk, hid)
                                has_score = bool(pair and pair.get("entity_id")
                                                 and pair.get("item_id"))
                        except Exception:
                            pass
                    st["has_score"] = has_score
                    self._json(st)
                except Exception as e:
                    self._json({"ok": False, "error": str(e)[:100]})
                return

            # Web 端点某道题 → 同步给悬浮窗
            if path == "/api/overlay/select":
                self._json(_select_overlay(data))
                return

            # 本地资源包：当前题（不联网/不登录/不提权）
            if path == "/api/local/current":
                d = localpack.parse_current(window=float(data.get("window", 0) or 0))
                if not d:
                    self._json({"ok": False, "empty": True,
                                "error": "本地没有资源包，先在 E听说 里打开一份作业"})
                else:
                    self._json({"ok": True, **d})
                return

            if path == "/api/local/packs":
                self._json({"ok": True, "stats": localpack.stats(),
                            "packs": localpack.list_packs()[:200]})
                return

            # ── 网页查看器（免登录）：按 set_id 列出作业的所有题型包 ──
            if path == "/api/local/view":
                self._json(_local_view(data))
                return

            # ── 导出单份作业为独立 HTML（可发给同学） ──
            if path == "/api/local/share":
                self._json(_local_share(data))
                return

            # 探测悬浮窗是否在跑（有没有客户端在轮询）
            if path == "/api/overlay/ping":
                ov = store.get_overlay()
                last = float(ov.get("_pulledAt") or 0)
                self._json({
                    "ok": True,
                    "running": (time.time() - last) < 4 if last else False,
                    "hasData": bool(ov),
                })
                return

            # ── 开始 / 停止 做题（自动跟随）──
            if path == "/api/follow/start":
                ov = store.get_overlay()
                if not ov.get("items"):
                    self._json({"ok": False,
                                "error": "先打开一份作业（悬浮窗里要有题）"})
                    return
                if not screen_ocr.find_ets_window():
                    self._json({"ok": False,
                                "error": "没找到 E听说 窗口，先把客户端打开并进入做题页"})
                    return
                store.set_follow(running=True, error="", hits=0, misses=0,
                                 threshold=float(data.get("threshold", 0.42) or 0.42),
                                 interval=float(data.get("interval", 2.5) or 2.5))
                self._json({"ok": True, "follow": store.get_follow()})
                return

            if path == "/api/follow/stop":
                store.set_follow(running=False)
                self._json({"ok": True, "follow": store.get_follow()})
                return

            if path == "/api/follow/status":
                self._json({"ok": True, "follow": store.get_follow()})
                return

            # 悬浮窗侧调用：扫一次屏幕并推进 index
            if path == "/api/follow/scan":
                self._json(_scan_and_follow(data.get("force")))
                return

            # 单次测试识别（不改变跟随状态）
            if path == "/api/ocr/test":
                ov = store.get_overlay()
                items = ov.get("items") or []
                if not items:
                    self._json({"ok": False, "error": "没有题目"})
                    return
                r = screen_ocr.scan_once(items, 0.42)
                self._json(r)
                return

            if path == "/api/logout":
                store.clear_auth()
                self._json({"ok": True})
                return

            self._json({"ok": False, "error": "not found"}, 404)

        except Exception as e:
            import traceback
            traceback.print_exc()
            self._json({"ok": False, "error": f"服务端异常: {type(e).__name__}: {e}",
                        "trace": traceback.format_exc()[-1200:]})



def main():
    # 启动快速清理的模板自动捕获线程（E听说 运行时自动 hook，幂等）
    try:
        from felocal import autoclear
        autoclear.start_capture()
        print("模板捕获  →  已启动（E听说 提交的 sync-v2 自动入库）")
    except Exception as e:
        print(f"模板捕获  →  启动失败: {e}")

    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    print(f"SJDDADADAD  →  http://127.0.0.1:{PORT}")
    print(f"数据目录  →  {store.DATA_DIR}")
    print("E听说 启动时自动打开网页 · Ctrl+C 退出\n")


    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")


if __name__ == "__main__":
    main()
