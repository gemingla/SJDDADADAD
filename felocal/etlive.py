# -*- coding: utf-8 -*-
"""
全题型适配检查 + 从 CDP 页面文本提取小题。

关键认知：
    1. pager（2/4）= 第 2 个题型，共 4 个题型（不是小题）
    2. 小题在 iframe 的文本里，形如 "1. xxx  2. yyy"
    3. 当前小题=用户停留的那个，可从 DOM 高亮判断

输出统一结构：
    {type, setName, typeIndex, typeTotal, subIndex, subTotal,
     stems: [题干...], frameText}
"""
import json
import re
import sys

sys.path.insert(0, r"PROJECT_ROOT")
from felocal import cdp

# 从 iframe 文本里拆小题的正则
RE_SUB = re.compile(r"(?:^|\n|\s)(\d{1,2})[.、．]\s*(.+?)(?=(?:\s\d{1,2}[.、．]\s)|\Z)",
                    re.S)

JS = r"""
(function () {
  var out = { hash: location.hash };

  var main = (document.body.innerText || '').replace(/\u00a0/g, ' ');
  out.main = main.replace(/[ \t]+/g, ' ').replace(/\n{2,}/g, '\n').slice(0, 1200);

  // 题型列表（左侧菜单文字）
  var TYPES = ['朗读句子', '交际应答', '复述', '表达',
               '听后选择', '听后记录', '短文朗读'];
  out.menuTypes = TYPES.filter(function (t) { return main.indexOf(t) >= 0; });

  // 当前题型标题「X（本题Y分）」
  var mt = main.match(/(朗读句子|交际应答|复述|表达|听后选择|听后记录|短文朗读)\s*[（(]\s*本题\s*([\d.]+)\s*分/);
  out.curType = mt ? mt[1] : '';
  out.curScore = mt ? mt[2] : '';

  // 题型分页 "2 / 4"
  var mp = main.match(/(\d+)\s*\/\s*(\d+)/);
  out.pager = mp ? [parseInt(mp[1]), parseInt(mp[2])] : null;

  // iframe 文本
  out.frameText = '';
  var fs = document.querySelectorAll('iframe');
  if (fs.length) {
    try {
      var d = fs[0].contentDocument;
      if (d && d.body) {
        out.frameText = (d.body.innerText || '')
          .replace(/\u00a0/g, ' ')
          .replace(/[ \t]+/g, ' ');
      }
    } catch (e) { out.frameError = String(e).slice(0, 50); }
  }

  // set_id
  var ms = location.hash.match(/set_id=(\d+)/);
  out.setId = ms ? ms[1] : '';

  return JSON.stringify(out);
})()
"""


def parse_subs(frame_text: str) -> list[tuple[int, str]]:
    """从 iframe 文本拆小题：[(序号, 题干)]"""
    if not frame_text:
        return []
    # 先按行切，再合并连续的非编号行
    lines = [x.strip() for x in frame_text.split("\n")]
    out = []
    cur_no = None
    cur_buf = []

    for ln in lines:
        if not ln:
            continue
        m = re.match(r"^(\d{1,2})[.、．]\s*(.*)$", ln)
        if m:
            if cur_no is not None:
                out.append((cur_no, " ".join(cur_buf).strip()))
            cur_no = int(m.group(1))
            cur_buf = [m.group(2)]
        elif cur_no is not None:
            # 说明性文字排除
            if any(k in ln for k in ("Directions", "根据你听到", "准备时间",
                                     "朗读时间", "本题", "暂停", "上一步")):
                continue
            cur_buf.append(ln)

    if cur_no is not None:
        out.append((cur_no, " ".join(cur_buf).strip()))

    # 过滤空题干
    return [(n, t) for n, t in out if t]


def read_live() -> dict:
    """读实时状态（含小题拆解）"""
    targets = cdp.list_targets()
    if not targets:
        return {"ok": False, "error": "无 CDP 页面"}

    ws_url = targets[0].get("webSocketDebuggerUrl")
    raw, err = cdp.eval_js(ws_url, JS)
    if err:
        return {"ok": False, "error": err[:150]}

    d = json.loads(raw)
    subs = parse_subs(d.get("frameText") or "")

    return {
        "ok": bool(d.get("curType")),
        "route": d.get("hash"),
        "setId": d.get("setId"),
        "typeName": d.get("curType"),
        "score": d.get("curScore"),
        "typeIndex": (d.get("pager") or [None, None])[0],
        "typeTotal": (d.get("pager") or [None, None])[1],
        "menuTypes": d.get("menuTypes"),
        "subs": subs,
        "subTotal": len(subs),
        "frameText": (d.get("frameText") or "")[:3000],
        "main": (d.get("main") or "")[:600],
    }


if __name__ == "__main__":
    r = read_live()
    print("=" * 68)
    print(f"路由     : {r.get('route')}")
    print(f"set_id   : {r.get('setId')}")
    print(f"当前题型 : {r.get('typeName')}（{r.get('score')} 分）")
    print(f"题型进度 : 第 {r.get('typeIndex')} / {r.get('typeTotal')} 个题型")
    print(f"小题数   : {r.get('subTotal')}")
    print()
    print("左侧题型:")
    for t in (r.get("menuTypes") or []):
        print(f"   {t}")
    print()
    print("小题:")
    for no, text in (r.get("subs") or [])[:8]:
        print(f"   {no}. {text[:64]}")
    if r.get("error"):
        print(f"\n错误: {r['error']}")
