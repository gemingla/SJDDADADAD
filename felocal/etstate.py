# -*- coding: utf-8 -*-
"""
通过 CDP 精确读取 E听说 状态 —— 根本方案（v2）。

实测结论（2026-11-28）：
    ETSShell 开放 CDP 端口 127.0.0.1:10086，可以：
        * 读 location.hash  → 题型（#/readAloud_resource）
        * 读 document.body.innerText → 作业名、题目区文字
        * 读 iframe.contentDocument → 朗读原文全文

    这比截图/OCR/内存都准，且不需要提权、不受窗口遮挡影响、耗时 ~50ms。

为什么不靠菜单高亮：
    菜单文字不在 DOM 里（可能是 canvas 或图片渲染），
    但路由 hash 已经足够判断题型。
"""
from __future__ import annotations

import json
import re
import sys

try:
    from . import cdp
except ImportError:
    import cdp

# 路由关键字 → structure_type 候选列表（按优先级）
# 注意：一个路由可能对应多种 structure_type，要用页面文字/原文最终确定
ROUTE_MAP = (
    # 听说测试（整套）：路由只是 mockExamDetail，题型在页面文字里
    ("mockexamdetail", ()),
    ("mockexam", ()),
    ("examdetail", ()),
    ("readaloud", ("collector.word", "collector.read")),
    ("read_aloud", ("collector.word", "collector.read")),
    ("quickresponse", ("collector.dialogue",)),
    ("quick_response", ("collector.dialogue",)),
    ("dialogue", ("collector.dialogue",)),
    ("retell", ("collector.picture",)),
    ("repeat", ("collector.picture",)),
    ("picture", ("collector.picture",)),
    ("expression", ("collector.picture",)),
    ("express", ("collector.picture",)),
    ("writing", ("collector.picture",)),
    ("choose", ("collector.choose",)),
    ("fill", ("collector.fill",)),
    ("word", ("collector.word",)),
)

# 页面文字兜底（同样返回候选列表）
TEXT_MAP = (
    ("朗读句子", ("collector.read",)),
    ("交际应答", ("collector.dialogue",)),
    ("复述", ("collector.picture",)),
    ("表达", ("collector.picture",)),
    ("听后选择", ("collector.choose",)),
    ("听后记录", ("collector.fill",)),
    ("短文朗读", ("collector.word", "collector.read")),
)

# 题型标题模式：「交际应答（本题2.5分）」——这是最可靠的当前题型标志
RE_CURRENT_TYPE = re.compile(
    r"(朗读句子|交际应答|复述|表达|听后选择|听后记录|短文朗读)"
    r"\s*[（(]\s*本题")

STATE_JS = r"""
(function () {
  var out = {};
  out.hash = location.hash || '';
  out.title = document.title || '';

  // 页面文字（主文档）
  var main = (document.body.innerText || '')
    .replace(/\u00a0/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{2,}/g, '\n');
  out.mainText = main.slice(0, 3000);
  // 第一行通常是作业名
  out.firstLine = (main.split('\n')[0] || '').trim().slice(0, 80);

  // iframe 文字（题目原文）
  out.frames = [];
  var fs = document.querySelectorAll('iframe');
  for (var i = 0; i < fs.length && i < 3; i++) {
    var f = fs[i];
    var o = { idx: i, src: (f.src || '').slice(0, 60), text: '' };
    try {
      var d = f.contentDocument;
      if (d && d.body) {
        o.text = (d.body.innerText || '')
          .replace(/\u00a0/g, ' ')
          .replace(/[ \t]+/g, ' ')
          .replace(/\n{2,}/g, '\n')
          .slice(0, 5000);
      }
    } catch (e) {
      o.error = String(e).slice(0, 60);
    }
    out.frames.push(o);
  }

  // 分页 "1/4"
  var m = main.match(/(\d+)\s*\/\s*(\d+)/);
  out.pager = m ? [parseInt(m[1]), parseInt(m[2])] : null;

  // set_id：优先从路由拿，其次从页面数据
  var sid = '';
  var ms = location.hash.match(/set_id=(\d+)/);
  if (ms) sid = ms[1];
  if (!sid) {
    try {
      var el = document.querySelector('#app');
      var v = el && el.__vue__;
      if (v) {
        var dd = v.$data || {};
        sid = String(dd.set_id || dd.setId || dd.homeworkId || '');
      }
    } catch (e) {}
  }
  out.setId = sid;

  return JSON.stringify(out);
})()
"""


def read_state() -> dict:
    """
    读当前页面状态。

    返回：
        {ok, route, type, firstLine, mainText, frameText, pager, error}
    """
    if not cdp.probe_port():
        return {"ok": False, "error": "CDP 端口 10086 未开放（E听说 未运行？）"}

    targets = cdp.list_targets()
    if not targets:
        return {"ok": False, "error": "没有可用的 CDP 页面"}

    page = None
    for t in targets:
        u = (t.get("url") or "").lower()
        if "ets100" in u:
            page = t
            break
    if not page:
        page = targets[0]

    ws = page.get("webSocketDebuggerUrl")
    if not ws:
        return {"ok": False, "error": "页面缺少 ws 地址"}

    raw, err = cdp.eval_js(ws, STATE_JS)
    if err:
        return {"ok": False, "error": f"JS 执行失败: {err[:160]}"}
    try:
        d = json.loads(raw)
    except Exception:
        return {"ok": False, "error": "CDP 返回格式异常"}

    route = (d.get("hash") or "").lower()
    main_text = d.get("mainText") or ""
    frames = d.get("frames") or []
    frame_text = frames[0].get("text", "") if frames else ""

    types: tuple = ()
    cur_type_name = ""
    method = ""

    # ── 判据 1：题型标题「X（本题Y分）」—— 最可靠 ──
    m = RE_CURRENT_TYPE.search(main_text)
    if m:
        cur_type_name = m.group(1)
        for kw, cands in TEXT_MAP:
            if kw == cur_type_name:
                types = cands
                method = "title"
                break

    # ── 判据 2：路由 ──
    if not types:
        for kw, cands in ROUTE_MAP:
            if kw in route:
                if cands:
                    types = cands
                    method = "route"
                break

    # ── 判据 3：页面文字（任意位置出现题型名）──
    if not types:
        for kw, cands in TEXT_MAP:
            if kw in main_text[:1200]:
                types = cands
                cur_type_name = cur_type_name or kw
                method = "text"
                break

    return {
        "ok": bool(types),
        "route": d.get("hash") or "",
        "setId": d.get("setId") or "",
        "type": types[0] if types else "",
        "types": list(types),
        "typeName": cur_type_name,
        "method": method,
        "title": d.get("title") or "",
        "firstLine": d.get("firstLine") or "",
        "mainText": main_text,
        "frameText": frame_text,
        "pager": d.get("pager"),
        "error": "" if types else f"无法判断题型（路由 {route[:50]}）",
    }


if __name__ == "__main__":
    r = read_state()
    print("=" * 64)
    print(f"路由: {r.get('route')}")
    print(f"题型: {r.get('type') or '(未识别)'}")
    print(f"作业: {r.get('firstLine')}")
    print(f"分页: {r.get('pager')}")
    print()
    if r.get("frameText"):
        lines = [x.strip() for x in r["frameText"].split("\n") if x.strip()]
        print(f"题目原文（{len(lines)} 行）:")
        for ln in lines[:6]:
            print(f"   {ln[:70]}")
    elif r.get("mainText"):
        print("主文档文字（前 300）:")
        print("   " + r["mainText"][:300].replace("\n", " | "))
    if r.get("error"):
        print(f"\n错误: {r['error']}")
