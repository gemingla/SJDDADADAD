# -*- coding: utf-8 -*-
"""
本地资源包读取 —— 新架构的核心。

E听说 做题时会自己把资源包解压到：
    %APPDATA%\\ETS\\<set_id>\\content_<real_id>\\
        content.json    题目 + 答案 + 翻译（明文）
        info.json       题目代码表
        data.json       题型配置
        material/       音频、图片

这条路的好处：
    * 不联网      —— 不碰 ets100 服务器
    * 不登录      —— 不会被客户端踢掉 token
    * 不提权      —— 普通用户就能读自己的 AppData
    * 永远最新    —— 客户端自己解压的，老师改了答案立刻生效
    * 与客户端天然共存 —— 只读文件，不碰它的进程

「当前在做哪道题」怎么判断：
    E听说 播放音频/加载页面会读这些文件，
    所以按文件访问时间排序，最近的就是当前题。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import defaultdict


def _app_dir() -> str:
    """程序数据根目录：源码运行=项目根；打包成 exe=exe 所在目录"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    from . import parser as _parser
except Exception:                                    # 直接运行时
    import sys as _sys
    _sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from felocal import parser as _parser


def ets_root() -> str:
    """E听说 本地数据目录"""
    base = os.environ.get("APPDATA") or \
        os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(base, "ETS")


def list_packs(root: str = "") -> list[dict]:
    """
    列出所有本地资源包。

    返回 [{setId, realId, path, mtime, atime, hasAudio}]
    """
    root = root or ets_root()
    if not os.path.isdir(root):
        return []

    out = []
    for set_id in os.listdir(root):
        sp = os.path.join(root, set_id)
        if not os.path.isdir(sp) or not set_id.isdigit():
            continue
        try:
            names = os.listdir(sp)
        except OSError:
            continue
        for name in names:
            if not name.startswith("content_"):
                continue
            p = os.path.join(sp, name)
            if not os.path.isdir(p):
                continue
            real_id = name[len("content_"):]
            cj = os.path.join(p, "content.json")
            if not os.path.exists(cj):
                continue
            try:
                st = os.stat(cj)
            except OSError:
                continue
            # 目录里所有文件里最新的访问时间（播放音频会刷新）
            atime = st.st_atime
            for f in _walk(p):
                try:
                    a = os.stat(f).st_atime
                    if a > atime:
                        atime = a
                except OSError:
                    pass
            out.append({
                "setId": set_id,
                "realId": real_id,
                "path": p,
                "mtime": st.st_mtime,
                "atime": atime,
                "hasAudio": os.path.exists(os.path.join(p, "material",
                                                        "content.mp3")),
            })
    return out


def _walk(p):
    for dp, _dn, fn in os.walk(p):
        for f in fn:
            yield os.path.join(dp, f)


def read_pack(path: str) -> dict | None:
    """读一个资源包，返回解析后的结构"""
    cj = os.path.join(path, "content.json")
    if not os.path.exists(cj):
        return None
    try:
        with open(cj, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return None
    return raw


def parse_pack(path: str, group: str = "") -> dict | None:
    """
    读 + 解析一个资源包，统一成和 service.parse_homework 相同的结构。

    返回 {realId, setId, group, type, typeLabel, tag, questions, passage, ...}
    """
    raw = read_pack(path)
    if not raw or not isinstance(raw, dict):
        return None

    st = raw.get("structure_type") or ""
    sec = _parser.parse_content_json(raw, group=group or st)

    real_id = str((raw.get("info") or {}).get("stid") or "")
    if not real_id:
        real_id = os.path.basename(path).replace("content_", "")

    set_id = os.path.basename(os.path.dirname(path))

    return {
        "realId": real_id,
        "setId": set_id,
        "group": sec.group,
        "type": sec.structure_type,
        "typeLabel": sec.type_label,
        "passage": sec.passage,
        "topic": sec.topic,
        "error": sec.error,
        "audio": sec.audio,
        "image": sec.image,
        "path": path,
        "questions": [
            {
                "no": q.no,
                "stem": q.stem,
                "kind": q.kind,
                "note": q.note,
                "answers": q.answers,
                "answerCount": len(q.answers),
                "options": [{"label": o.label, "text": o.text}
                            for o in q.options],
                "correct": q.correct_label(),
                "audio": q.audio,
                "image": q.image,
            }
            for q in sec.questions
        ],
    }


def current_pack(root: str = "", window: float = 0) -> dict | None:
    """
    当前正在做的题 —— 按访问时间取最近的。

    window > 0 时只认 window 秒内访问过的（避免拿到历史题）。
    """
    packs = list_packs(root)
    if not packs:
        return None
    packs.sort(key=lambda x: x["atime"], reverse=True)
    top = packs[0]
    if window and (time.time() - top["atime"]) > window:
        return None
    return top


_memory_probe: dict = {}


def set_memory_probe(r: dict | None) -> None:
    """进程内内存结果直接传入（独立桌面版用，零磁盘写入）"""
    global _memory_probe
    _memory_probe = r or {}


def read_current_qid() -> dict | None:
    """
    读当前题目信息：优先用进程内内存桥（桌面 exe），否则读 memwatch 写的文件。
    """
    if _memory_probe:
        d = _memory_probe
        if d.get("ok") and time.time() - float(d.get("ts") or 0) <= 5:
            return d

    fp = os.path.join(_app_dir(), "data", "current_qid.json")
    if not os.path.exists(fp):
        return None
    try:
        with open(fp, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return None
    if not d.get("ok"):
        return None
    # 超过 5 秒视为过期
    if time.time() - float(d.get("ts") or 0) > 5:
        return None
    return d


# 题型识别缓存：CDP 很快（~60ms），但仍做 1.5 秒缓存避免频繁建 WS
_state_cache: dict = {"ts": 0.0, "ok": False, "type": "", "types": [],
                      "typeName": "", "route": "", "setId": "",
                      "firstLine": "", "frameText": "", "pager": None,
                      "method": "", "error": ""}
_STATE_TTL = 1.5


def read_ets_state(force: bool = False) -> dict:
    """带缓存的 CDP 状态读取（字段必须与 etstate.read_state 一一对应）"""
    now = time.time()
    if not force and now - _state_cache["ts"] < _STATE_TTL:
        return dict(_state_cache)
    try:
        from . import etstate
        r = etstate.read_state()
    except Exception as e:
        r = {"ok": False, "error": str(e)[:100]}

    _state_cache.update({
        "ts": now,
        "ok": r.get("ok", False),
        "type": r.get("type") or "",
        "types": r.get("types") or [],
        "typeName": r.get("typeName") or "",
        "route": r.get("route") or "",
        "setId": str(r.get("setId") or ""),
        "firstLine": r.get("firstLine") or "",
        "frameText": r.get("frameText") or "",
        "pager": r.get("pager"),
        "method": r.get("method") or "",
        "error": r.get("error", ""),
    })
    return dict(_state_cache)


def _extract_job_name(text: str) -> str:
    """从页面首行提取作业名（形如 "Unit 6 C ... 短文 朗读"）"""
    t = (text or "").strip()
    if not t:
        return ""
    # 去掉结尾的时间戳（"18:56"）
    t = re.sub(r"\s+\d{1,2}:\d{2}\s*$", "", t)
    return t[:60]


# 页面题型名 → structure_type
NAME_TO_TYPE = {
    "朗读句子": ("collector.read",),
    "交际应答": ("collector.dialogue",),
    "复述": ("collector.picture",),
    "表达": ("collector.picture",),
    "听后选择": ("collector.choose",),
    "听后记录": ("collector.fill",),
    "短文朗读": ("collector.word", "collector.read"),
}

# 听说测试的题型顺序（与 typeIndex 对应）
# 实测：每个 set 的包顺序固定为
#   read×3 / dialogue / picture / picture
# 而题目顺序是 朗读句子(1) 交际应答(2) 复述(3) 表达(4)
EXAM_TYPE_ORDER = ("朗读句子", "交际应答", "复述", "表达")

# 实时状态缓存（etlive 较慢，1.2 秒）
_live_cache: dict = {"ts": 0.0, "ok": False, "typeName": "", "setId": "",
                     "frameText": "", "mainText": "", "subs": [],
                     "typeIndex": None, "typeTotal": None, "route": ""}
_LIVE_TTL = 1.2


def _read_live_state(force: bool = False) -> dict:
    """带缓存的实时状态（含小题拆解）"""
    now = time.time()
    if not force and now - _live_cache["ts"] < _LIVE_TTL:
        return dict(_live_cache)
    try:
        from . import etlive
        r = etlive.read_live()
    except Exception as e:
        r = {"ok": False, "error": str(e)[:100]}

    _live_cache.update({
        "ts": now,
        "ok": r.get("ok", False),
        "typeName": r.get("typeName") or "",
        "setId": str(r.get("setId") or ""),
        "frameText": r.get("frameText") or "",
        "mainText": r.get("main") or "",
        "subs": r.get("subs") or [],
        "typeIndex": r.get("typeIndex"),
        "typeTotal": r.get("typeTotal"),
        "route": r.get("route") or "",
        "error": r.get("error", ""),
    })
    return dict(_live_cache)


def _pick_by_exam_type(cands: list[dict], type_name: str,
                       live: dict) -> dict | None:
    """
    听说测试里区分「复述」和「表达」——两者 structure_type 都是
    collector.picture，但题目不同。

    实测规律（set 958811 / 958816 / 958821 都一致）：
        picture[0] topic = 具体事件（Learning a life skill / Yiming's Change）
                            → 复述（听对话后复述）
        picture[1] topic = 抽象主题（A story of overcoming difficulties /
                            Changes during teenage years /
                            Common troubles of teenagers）
                            → 表达（按提示自由表达）

    另外：表达题的 value 通常为空、只有 topic+keypoint；
         复述题的 value 是一段对话原文。
    """
    if len(cands) < 2:
        return cands[0] if cands else None

    # 按 realId 排序，picture[0] = 复述，picture[1] = 表达
    cands = sorted(cands, key=lambda x: int(x["realId"])
                   if x["realId"].isdigit() else 0)

    infos = []
    for p in cands:
        raw = read_pack(p["path"]) or {}
        info = raw.get("info") if isinstance(raw, dict) else {}
        infos.append(info or {})

    # 用 value 长度区分：有对话原文的是复述，空的是表达
    def has_dialog(info: dict) -> bool:
        v = str(info.get("value") or "").strip()
        # 含 "M:" "W:" 这类对话标记
        return len(v) >= 60 and ("M:" in v or "W:" in v or "<p>M" in v
                                 or "<p>W" in v)

    if type_name == "复述":
        # 优先找有对话原文的
        for p, info in zip(cands, infos):
            if has_dialog(info):
                return p
        return cands[0]

    if type_name == "表达":
        # 优先找没有对话原文（只有 topic/keypoint）的
        for p, info in zip(cands, infos):
            if not has_dialog(info):
                return p
        return cands[-1]

    return cands[0]
def _match_by_frame(frame_text: str, cands: list[dict],
                    page_text: str = "") -> dict | None:
    """
    用页面文字匹配候选包，返回最像的那个。

    匹配源（按可靠性）：
        1. iframe 原文（题干/朗读材料）
        2. 页面主文档文字（含题型标题、题目描述）
        3. 包的 topic / keypoint 与页面文字交叉匹配
    """
    ft = (frame_text or "").strip()
    pt = (page_text or "").strip()
    if not ft and not pt:
        return None
    if not cands:
        return None

    full_norm = re.sub(r"\s+", " ", (ft + "\n" + pt).lower())
    # 取前两句做指纹
    lines = [x.strip() for x in ft.split("\n") if x.strip()]
    probe = " ".join(lines[:2])[:220]
    pnorm = re.sub(r"\s+", " ", probe.lower())
    page_norm = re.sub(r"\s+", " ", pt.lower())

    best = (0.0, None)
    for p in cands:
        raw = read_pack(p["path"])
        if not isinstance(raw, dict):
            continue
        info = raw.get("info") or {}

        # ── A. topic 出现在页面文字里（表达/复述题最有效）──
        topic = str(info.get("topic") or "").strip()
        if len(topic) >= 8:
            tnorm = re.sub(r"\s+", " ", topic.lower())
            if tnorm and tnorm in page_norm:
                return p
            # topic 的词出现在页面里（允许改写）
            tw = set(tnorm.split())
            if len(tw) >= 3:
                ptw = set(page_norm.split())
                if tw and len(tw & ptw) / len(tw) >= 0.75:
                    return p

        # ── B. 正文/小题/关键句 ──
        hay = " ".join(str(info.get(k) or "")
                       for k in ("value", "st_nr", "topic", "keypoint",
                                 "read_title", "analyze", "translate",
                                 "ask"))
        for q in (info.get("question") or []):
            if isinstance(q, dict):
                hay += " " + str(q.get("ask") or "")
        for q in (info.get("xtlist") or []):
            if isinstance(q, dict):
                hay += " " + str(q.get("xt_value") or "")

        hnorm = re.sub(r"\s+", " ", hay.lower())
        if not hnorm:
            continue

        # b1) 指纹前 60 字命中
        key60 = pnorm[:60]
        if key60 and key60 in hnorm:
            return p

        # b2) 包的正文出现在屏幕原文里
        v = str(info.get("value") or "").strip()
        vnorm = re.sub(r"\s+", " ", v.lower())
        if len(vnorm) >= 40:
            seg = vnorm[:80]
            if seg and seg in full_norm:
                return p

        # b3) 小题题干命中
        for q in (info.get("question") or []):
            if not isinstance(q, dict):
                continue
            ask = re.sub(r"^ets_th\d+\s*", "",
                         str(q.get("ask") or "")).strip()
            ask = re.sub(r"<[^>]+>", "", ask).strip().lower()
            if len(ask) >= 20 and ask[:60] in full_norm:
                return p

        # b4) 词重叠打分
        pw = set(pnorm.split())
        hw = set(hnorm.split())
        if pw and hw:
            inter = len(pw & hw) / len(pw)
            if inter > best[0]:
                best = (inter, p)

    if best[1] and best[0] >= 0.55:
        return best[1]
    return None


def _pick_active(root: str = "") -> dict | None:
    """
    挑出「真正正在做」的包 —— 全题型适配版。

    判据（按可靠性）：
        1. CDP 实时状态（etlive）：set_id + 题型名 + 小题数
           —— 不需要提权、不受遮挡、~100ms
        2. CDP 原文匹配：iframe 文本 vs 包的 value
        3. 内存 entity_id
        4. atime / realId 兜底
    """
    packs = list_packs(root)
    if not packs:
        return None

    # ── 判据 0：内存 entity_id（程序内嵌内存读取，每 0.5 秒刷新）──
    qid = read_current_qid()
    if qid and qid.get("entityId"):
        eid = str(qid["entityId"])
        hit = next((p for p in packs if p["realId"] == eid), None)
        if hit:
            return hit

    # ── 判据 1：CDP 实时状态 ──
    live = _read_live_state()
    if live.get("ok"):
        types = NAME_TO_TYPE.get(live.get("typeName") or "", ())
        cdp_set = str(live.get("setId") or "").strip()

        if types:
            # 1a) set + 题型 双限定
            if cdp_set:
                scoped = [p for p in packs if p["setId"] == cdp_set]
                if scoped:
                    inner = []
                    for p in scoped:
                        raw = read_pack(p["path"])
                        if isinstance(raw, dict) and \
                                raw.get("structure_type") in types:
                            inner.append(p)
                    if inner:
                        inner.sort(key=lambda x: int(x["realId"])
                                   if x["realId"].isdigit() else 0)

                        type_name = live.get("typeName") or ""

                        # 听说测试：复述/表达共用一个 structure_type，
                        # 必须按话题/对话特征区分（单项作业同样适用）
                        if type_name in ("复述", "表达") and len(inner) > 1:
                            picked = _pick_by_exam_type(
                                inner, type_name, live)
                            if picked:
                                return picked

                        # 其他情况：多包时用页面文字匹配
                        if len(inner) > 1:
                            picked = _match_by_frame(
                                live.get("frameText"), inner,
                                live.get("mainText"))
                            if picked:
                                return picked
                        return inner[0]

            # 1b) 没有 set → 全库按题型 + 原文/页面匹配
            cands = []
            for p in packs:
                raw = read_pack(p["path"])
                if isinstance(raw, dict) and raw.get("structure_type") in types:
                    cands.append(p)
            if cands:
                picked = _match_by_frame(live.get("frameText"), cands,
                                         live.get("mainText"))
                if picked:
                    return picked
                cands.sort(key=lambda x: int(x["realId"])
                           if x["realId"].isdigit() else 0)
                return cands[-1]

    # ── 判据 2：CDP 路由（旧接口，兜底） ──
    st = read_ets_state()
    types = st.get("types") or ([st["type"]] if st.get("type") else [])
    if types:
        cdp_set = str(st.get("setId") or "").strip()
        if cdp_set:
            scoped = [p for p in packs if p["setId"] == cdp_set]
            inner = []
            for p in scoped:
                raw = read_pack(p["path"])
                if isinstance(raw, dict) and raw.get("structure_type") in types:
                    inner.append(p)
            if inner:
                inner.sort(key=lambda x: int(x["realId"])
                           if x["realId"].isdigit() else 0)
                return inner[0]

        cands = []
        for p in packs:
            raw = read_pack(p["path"])
            if isinstance(raw, dict) and raw.get("structure_type") in types:
                cands.append(p)
        if cands:
            picked = _match_by_frame(st.get("frameText"), cands)
            if picked:
                return picked

    # ── 判据 3：内存 entity_id ──
    eid = ""
    qid = read_current_qid()
    if qid and qid.get("entityId"):
        eid = str(qid["entityId"])
    if eid:
        hit = next((p for p in packs if p["realId"] == eid), None)
        if hit:
            return hit

    # ── 判据 3：小题音频 atime ──
    now = time.time()
    packs.sort(key=lambda x: -x["atime"])
    newest = packs[0]
    group = [p for p in packs if (newest["atime"] - p["atime"]) <= 1.0]

    best_audio = None
    for p in group:
        raw = read_pack(p["path"])
        if not isinstance(raw, dict):
            continue
        info = raw.get("info") or {}
        names = []
        for q in (info.get("xtlist") or []):
            if isinstance(q, dict):
                for kk in ("xt_wj", "xt_wj2"):
                    n = str(q.get(kk) or "").strip()
                    if n:
                        names.append(n)
        n = str(info.get("audio") or "").strip()
        if n:
            names.append(n)
        for n in names:
            fp = _find_file(p["path"], n)
            if not fp:
                continue
            try:
                a = os.stat(fp).st_atime
            except OSError:
                continue
            if now - a < 60:
                if best_audio is None or a > best_audio[0]:
                    best_audio = (a, p)

    if best_audio:
        return best_audio[1]

    def key(x):
        try:
            return int(x["realId"])
        except (ValueError, TypeError):
            return 0

    return max(group, key=key)


# 判据：atime 比 mtime 新多少算「正在做题」
# E听说 解压资源包时 mtime 一次，做题时反复读 → atime 远新于 mtime
IDLE_SECONDS = 45.0


def doing_state(root: str = "", idle: float = IDLE_SECONDS) -> dict:
    """
    判断当前是否在做题（不需要提权）。

    你要的判据：
        「有没有题目 ID」—— 拿不到题目 ID 就算没在做题。

    题目 ID 从哪来（三路，按可靠性）：
      1. 本地资源包 content.json 里的 stid（E听说 解压就有）
      2. 最近访问时间 < idle 秒（说明正在被读）
      3. E听说 进程在跑（必要条件）

    返回：
      {doing, reason, pack, age, etsRunning, questionId}
    """
    from . import screen_ocr

    running = screen_ocr.is_ets_running()
    if not running:
        return {"doing": False, "etsRunning": False, "questionId": "",
                "reason": "E听说 未运行"}

    packs = list_packs(root)
    if not packs:
        return {"doing": False, "etsRunning": True, "questionId": "",
                "reason": "本地没有资源包 —— 还没打开任何作业"}

    # 挑出真正在做的包（处理 atime 相同的情况）
    top = _pick_active(root)
    if not top:
        return {"doing": False, "etsRunning": True, "questionId": "",
                "reason": "没有可用的资源包"}
    now = time.time()
    age = now - top["atime"]

    # 内存刚读到这道题 → 它就是在做的题（不依赖文件 atime）
    mem = read_current_qid()
    mem_ok = bool(mem and mem.get("entityId")
                  and str(mem.get("entityId")) == str(top.get("realId")))

    # ── 核心判据：拿题目 ID ──
    raw = read_pack(top["path"])
    qid = ""
    if isinstance(raw, dict):
        qid = str((raw.get("info") or {}).get("stid") or "").strip()
    if not qid:
        qid = str(top["realId"] or "").strip()

    if not qid:
        return {"doing": False, "etsRunning": True, "age": round(age, 1),
                "pack": top, "questionId": "",
                "reason": "没拿到题目 ID —— 没在做题"}

    # 资源包太久没被读 → 没在做题（内存正在命中当前题时除外）
    if age > idle and not mem_ok:
        return {"doing": False, "etsRunning": True, "age": round(age, 1),
                "pack": top, "questionId": qid,
                "reason": f"最近 {age:.0f} 秒没有题目活动 —— 你并没在做题目"}

    return {"doing": True, "etsRunning": True,
            "age": 0.0 if mem_ok else round(age, 1),
            "pack": top, "questionId": qid, "reason": "正在做题"}


def parse_current(root: str = "", window: float = 0) -> dict | None:
    """当前题目的完整内容"""
    p = current_pack(root, window)
    if not p:
        return None
    d = parse_pack(p["path"])
    if d:
        d["atime"] = p["atime"]
        d["age"] = round(time.time() - p["atime"], 1)
    return d


def parse_doing(root: str = "", idle: float = IDLE_SECONDS) -> dict | None:
    """
    正在做的题；没在做题时返回 None。
    这是「不做题就显示未打开题目」的核心接口。

    附加字段：
        subIndex   当前是包内第几小题（0 起；判断不出来时为 -1）
        subTotal   包内小题总数
        subBy      判断依据（'audio' = 按小题音频 atime）
    """
    st = doing_state(root, idle)
    if not st["doing"]:
        return None
    d = parse_pack(st["pack"]["path"])
    if d:
        d["age"] = st["age"]
        d["subIndex"], d["subTotal"], d["subBy"] = _detect_sub(
            st["pack"]["path"], d)
        # 内存里的 order（当前第几小题）优先于音频 atime 推断
        qid = read_current_qid()
        qs = d.get("questions") or []
        if (qid and str(qid.get("entityId") or "") == str(d.get("realId") or "")
                and qs):
            try:
                on = int(qid.get("order") or 0)
            except (TypeError, ValueError):
                on = 0
            if 1 <= on <= len(qs):
                d["subIndex"] = on - 1
                d["subTotal"] = len(qs)
                d["subBy"] = "memory"
    return d


def _find_file(path: str, name: str) -> str:
    """在包目录及 material/ 下找文件"""
    if not name:
        return ""
    for sub in ("", "material"):
        fp = os.path.join(path, sub, name) if sub else os.path.join(path, name)
        if os.path.exists(fp):
            return fp
    return ""


def _detect_sub(pack_path: str, d: dict) -> tuple[int, int, str]:
    """
    判断当前是包内第几小题。

    依据：E听说 每小题有独立音频（content_1.mp3 / content_2.mp3 …），
    播放哪首就是当前小题。取 atime 最新的那首。

    返回 (index, total, by)
        index 0 起；判断不出来时 -1
    """
    qs = d.get("questions") or []
    total = len(qs)
    if total <= 1:
        return (0 if total == 1 else -1), total, "single"

    # 收集每个小题的音频文件
    cands: list[tuple[float, int]] = []
    for i, q in enumerate(qs):
        for key in ("audio", "audio2"):
            name = str(q.get(key) or "").strip()
            if not name:
                continue
            fp = _find_file(pack_path, name)
            if not fp:
                continue
            try:
                cands.append((os.stat(fp).st_atime, i))
            except OSError:
                pass

    if not cands:
        return -1, total, "none"

    cands.sort(reverse=True)
    newest_at, idx = cands[0]

    # 太久没播放 → 判断不出来
    if time.time() - newest_at > 600:
        return -1, total, "stale"

    return idx, total, "audio"


def packs_by_set(root: str = "") -> dict:
    """按 set_id 分组（一份作业 = 一个 set_id）"""
    out = defaultdict(list)
    for p in list_packs(root):
        out[p["setId"]].append(p)
    for k in out:
        out[k].sort(key=lambda x: x["realId"])
    return dict(out)


def stats(root: str = "") -> dict:
    packs = list_packs(root)
    by_set = packs_by_set(root)
    st = defaultdict(int)
    for p in packs:
        raw = read_pack(p["path"])
        if raw and isinstance(raw, dict):
            st[raw.get("structure_type") or "?"] += 1
    return {
        "root": root or ets_root(),
        "exists": os.path.isdir(root or ets_root()),
        "packs": len(packs),
        "sets": len(by_set),
        "types": dict(st),
    }


if __name__ == "__main__":
    s = stats()
    print("目录:", s["root"])
    print("存在:", s["exists"])
    print(f"资源包 {s['packs']} 个 / 作业 {s['sets']} 份")
    print("题型:", s["types"])
    print()
    cur = parse_current()
    if cur:
        print(f"最近访问: real_id={cur['realId']} set={cur['setId']} "
              f"{cur['age']} 秒前")
        print(f"  题型: {cur['typeLabel']} · {cur['group']}")
        print(f"  题目数: {len(cur['questions'])}")
        for q in cur["questions"][:3]:
            print(f"     [{q['no']}] {(q['stem'] or '')[:50]}")
            for a in (q["answers"] or [])[:2]:
                print(f"        → {str(a)[:60]}")
    else:
        print("没有资源包")
