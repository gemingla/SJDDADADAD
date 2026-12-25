# -*- coding: utf-8 -*-
"""
业务层：把 protocol + parser + store 串成「登录 → 列作业 → 取答案」。

所有会员/授权/远程开关都不在这里 —— 本机自用版不做任何功能门控。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import bank
from . import protocol as P
from . import store
from .parser import Question, Section, parse_content_json

_lock = threading.RLock()
_parsed_cache: dict[str, dict] = {}


# ─────────────────────────── 登录 ───────────────────────────
def login_password(phone: str, password: str) -> dict:
    """
    手机号 + 密码登录。
    - 正常：返回 ok + 账号列表
    - 1013 风控：返回 ok=False + needHuman=True，提示走畅言网页登录
    """
    st = store.load()
    dc = st.get("device_code") or P.new_device_code()

    try:
        body = P.login_password(phone, password, dc)
    except P.DeviceBindRequired:
        try:
            body = P.bind_device(phone, password, dc)
        except P.EtsError as e:
            return {"ok": False, "error": f"设备绑定失败：{e.msg}", "code": e.code}
    except P.RiskControlError as e:
        store.update(device_code=dc, phone=phone)
        return {
            "ok": False, "riskControl": True, "code": e.code,
            "error": "e听说 限制登录尝试次数，密码登录通道已被风控。",
            "hint": "改用「讯飞网页登录」：在弹出的浏览器里输密码 + 图形验证码，走通行证换 token，这条路没有风控。",
        }
    except P.EtsError as e:
        return {"ok": False, "error": e.msg, "code": e.code}

    token = body["token"]
    store.update(phone=phone, password=password, device_code=dc, token=token)
    store.update(parent_account_id="", selected_ecard_id="")
    return _after_token(token)


def login_changyan(uid: str, captcha_result: str) -> dict:
    """畅言通行证换 token（网页登录捕获到的 uid + captchaResult）"""
    st = store.load()
    dc = st.get("device_code") or P.new_device_code()
    try:
        body = P.login_changyan(uid, captcha_result, dc)
    except P.EtsError as e:
        return {"ok": False, "error": e.msg, "code": e.code}

    token = body["token"]
    store.update(device_code=dc, token=token,
                 changyan_uid=uid, recent_account_id=body.get("recent_account_id", ""),
                 grade_name=body.get("grade_name", ""))
    store.update(parent_account_id="", selected_ecard_id="")
    return _after_token(token)


def _after_token(token: str) -> dict:
    """拿到 token 后统一走：取账号列表 → 自动选或让用户选"""
    try:
        cards = P.list_ecards(token)
    except P.EtsError as e:
        return {"ok": False, "error": f"取账号列表失败：{e.msg}", "code": e.code}

    valid = P.pick_valid(cards)
    if not valid:
        return {"ok": False, "error": "该账号下没有可用年级/班级（可能未加入班级）"}

    accounts = [{"index": i, "label": c.label(), "id": c.id, "parent_id": c.parent_id,
                 "grade": c.grade, "name": c.name, "class_id": c.class_id,
                 "valid": c.valid}
                for i, c in enumerate(valid)]

    if len(valid) == 1:
        select_account(0)
        return {"ok": True, "auto": True, "accounts": accounts,
                "selected": accounts[0]["label"]}

    return {"ok": True, "auto": False, "accounts": accounts}


def select_account(index: int) -> dict:
    st = store.load()
    token = st.get("token")
    if not token:
        return {"ok": False, "error": "还没登录", "needLogin": True}
    try:
        cards = P.list_ecards(token)
    except P.EtsError as e:
        return {"ok": False, "error": e.msg, "code": e.code}

    valid = P.pick_valid(cards)
    if not (0 <= index < len(valid)):
        return {"ok": False, "error": "序号越界"}
    c = valid[index]
    store.update(parent_account_id=c.parent_id, selected_ecard_id=c.id,
                 selected_ecard_name=c.label())
    return {"ok": True, "selected": c.label()}


def ensure_token() -> str | None:
    st = store.load()
    if st.get("token"):
        return st["token"]
    # 静默重登（只有存了密码才行）
    if st.get("phone") and st.get("password"):
        r = login_password(st["phone"], st["password"])
        if r.get("ok"):
            return store.load().get("token")
    return None


# ─────────────────────────── 作业 ───────────────────────────
_detail_cache: dict[str, tuple[float, dict]] = {}
_DETAIL_TTL = 90          # 详情缓存 90 秒
_DETAIL_WORKERS = 6       # 并发拉详情


def _detail_cached(token: str, hw_id: str, resource_id: str, pid: str) -> dict:
    """带缓存的详情请求。48 份作业串行要 10 秒，必须缓存 + 并发。"""
    key = f"{hw_id}:{resource_id}"
    now = time.time()
    hit = _detail_cache.get(key)
    if hit and now - hit[0] < _DETAIL_TTL:
        return hit[1]
    info = P.homework_info(token, hw_id, resource_id=resource_id,
                           parent_account_id=pid)
    _detail_cache[key] = (now, info)
    return info


def _fetch_all_details(token: str, items, pid: str) -> dict[str, dict]:
    """并发拉所有详情，返回 {hw_id: info}"""
    out: dict[str, dict] = {}
    jobs = []
    for h in items:
        jobs.append((h.id, str(h.raw.get("resource_id") or "")))

    with ThreadPoolExecutor(max_workers=_DETAIL_WORKERS) as pool:
        futures = {
            pool.submit(_detail_cached, token, hid, rid, pid): hid
            for hid, rid in jobs
        }
        for fu in as_completed(futures):
            hid = futures[fu]
            try:
                out[hid] = fu.result()
            except Exception as e:
                out[hid] = {"_error": str(e)[:120]}
    return out


def list_homeworks(scope: str = "todo") -> dict:
    """
    scope:
        "todo"  只拉待完成（官方 status=1，即 App 的「待完成 N」）
        "all"   拉全部历史（官方 status=2，实测 48 份）
        "done"  只拉已完成（从 all 里筛）
    """
    st = store.load()
    token = ensure_token()
    if not token:
        return {"ok": False, "needLogin": True, "error": "还没登录"}

    pid = st.get("parent_account_id")
    if not pid:
        r = _after_token(token)
        if not r.get("ok"):
            return r
        st = store.load()
        pid = st.get("parent_account_id")
        if not pid:
            return {"ok": True, "homeworks": [], "account": "",
                    "note": "请先选年级"}

    try:
        base_url, items = P.list_homeworks(
            token, pid, status="2" if scope in ("all", "done") else "1"
        )
    except P.EtsError as e:
        if e.code in (80004,):
            store.update(parent_account_id="")
            return {"ok": False, "error": e.msg, "code": e.code,
                    "hint": "已清空选中账号，刷新后重新选年级"}
        if e.code == 20004:
            store.update(token="")
            return {"ok": False, "needLogin": True,
                    "error": "登录已过期（官方 App 重新登录会踢掉这边）"}
        return {"ok": False, "error": e.msg, "code": e.code}

    store.update(cloud_base_url=base_url, last_list_at=int(time.time()))

    # ── 并发拉详情（分数只信详情，列表的 point 不可信）──
    details = _fetch_all_details(token, items, pid)

    payloads: list[dict] = []
    from . import vocab as _vocab
    for h in items:
        meta = P.homework_payload(h)
        info = details.get(h.id) or {}
        if _vocab.is_vocab(h.raw):
            si = _vocab.score_info(
                token, h.id, str(h.raw.get("resource_id") or "239"))
            if si:
                info.update(si)
        if info.get("_error"):
            meta.update({"detailOk": False,
                         "detailError": info["_error"],
                         "avgRatio": None})
        else:
            meta.update({
                "point": info.get("point", 0),
                "total": info.get("total") or meta["total"],
                "avgRatio": info.get("avgRatio"),
                "submit": info.get("submit", 0),
                "pass": info.get("pass", 0),
                "useTime": info.get("useTime", 0),
                "submitTime": info.get("submitTime", ""),
                "createTime": info.get("createTime", ""),
                "starCount": info.get("starCount", 0),
                "practiseCount": info.get("practiseCount", 0),
                "dimension": info.get("dimension") or {},
                "detailOk": True,
            })

        meta["status"], meta["statusKind"] = _status_of(meta)
        meta["scoreState"] = _score_state_of(meta)
        _attach_class_stats(meta)
        payloads.append(meta)

    items_meta = payloads

    if scope == "done":
        items_meta = [x for x in items_meta if x["statusKind"] == "done"]

    # 排序：待完成 → 已完成 → 已过期；同状态按截止时间由近到远
    order = {"todo": 0, "done": 1, "overdue": 2}
    items_meta.sort(key=lambda x: (
        order.get(x["statusKind"], 9),
        x["end"] if x["end"] else 9_999_999_999,
    ))

    return {
        "ok": True,
        "scope": scope,
        "account": st.get("selected_ecard_name") or "",
        "homeworks": items_meta,
        "stats": {
            "total": len(items_meta),
            "todo": sum(1 for x in items_meta if x["statusKind"] == "todo"),
            "done": sum(1 for x in items_meta if x["statusKind"] == "done"),
            "overdue": sum(1 for x in items_meta if x["statusKind"] == "overdue"),
        },
        "fetchedAt": int(time.time()),
    }


def _attach_class_stats(meta: dict) -> None:
    """
    处理班级均分。

    ⚠ 官方两个接口的 avg_point 单位不同，实测确认：
       列表接口  avg_point = 82     （百分数，100 分制）
       详情接口  avg_point = 0.82   （0~1 比例）
    统一成「与本题 total 同口径的分数」放进 meta["classAvg"]。

    另外一个坑：当班里只有自己一个人有成绩时，服务端会把均分算成自己的分，
    此时 avgRatio 与自己的得分率完全相等。这种「样本不足」要标出来，
    否则看起来像「我刚好等于平均分」。
    """
    r = meta.get("avgRatio")
    total = meta.get("total") or 0
    point = meta.get("point") or 0

    if r is None or total <= 0:
        meta["classAvg"] = None
        meta["classAvgKind"] = "none"
        return

    ratio = float(r)
    # 防御：万一拿到的是 82 这种百分数
    if ratio > 1.5:
        ratio /= 100.0
    ratio = max(0.0, min(1.0, ratio))

    meta["classAvg"] = round(ratio * total, 1)

    mine = (point / total) if total > 0 else 0
    if ratio <= 0:
        meta["classAvgKind"] = "none"
        meta["classAvg"] = None
    elif abs(ratio - mine) < 0.001:
        # 与自己的得分率完全相同 → 大概率样本里只有自己
        meta["classAvgKind"] = "self-only"
    else:
        meta["classAvgKind"] = "real"


def _status_of(h: dict) -> tuple[str, str]:
    """
    判定作业状态，对齐官方 App 的「待完成 / 已完成 / 已过期」。

    实测数据（48 份历史）：
        submit 恒为 0        —— 练习/作业类型不走 submit，这个字段没用
        pass   0 或 1        —— ★ 这才是「本次已完成（达标）」的标记
        status 恒为 1
        complete 恒为 100    —— 表示「题目都过了一遍」，不代表做完

    所以正确的判定是：
        pass == 1            → 已完成
        已过截止 且 pass == 0 → 已过期
        未过截止 且 pass == 0 → 待完成
    """
    end = h.get("end") or 0
    now = int(time.time())
    passed = (h.get("pass") or 0) >= 1
    overdue = end > 0 and end < now

    if passed:
        return ("已完成", "done")
    if overdue:
        return ("已过期", "overdue")
    return ("待完成", "todo")


def _score_state_of(h: dict) -> str:
    p = h.get("point") or 0
    t = h.get("total") or 0
    if p <= 0 or t <= 0:
        return "none"
    ratio = p / t
    if ratio >= 0.999:
        return "full"
    if ratio >= (h.get("passLine") or 0.6):
        return "pass"
    return "fail"


def _tag_for(url: str) -> str:
    name = url.split("/")[-1].split("?")[0]
    stem = os.path.splitext(name)[0]
    return stem or hashlib.md5(url.encode()).hexdigest()[:12]


def _merge_similar_sections(sections: list[Section]) -> list[Section]:
    """
    把连续同题型的小节合并。

    真实数据里「朗读句子」经常被拆成 st1/st2/st3 三个包，
    各自都是 collector.read 且只有一句话 —— 分三张卡看很碎，
    而且每包都带同一句「朗读原文（本题无标准答案…）」标题，合并后会重复四遍。

    这里合并成一个 Section，并把重复标题收掉：
      * 朗读类：清空 stem，用 note 承载原文；前端按序号排版
      * 其他：保留各自 stem
    """
    if not sections:
        return sections

    READ_LIKE = ("collector.read", "collector.word")
    merged: list[Section] = []

    for sec in sections:
        prev = merged[-1] if merged else None
        can_merge = (
            prev is not None
            and sec.structure_type
            and prev.structure_type == sec.structure_type
            and sec.structure_type in ("collector.read", "collector.choose", "collector.fill",
                                       "collector.word")
        )
        if not can_merge:
            merged.append(sec)
            continue

        # 组名拼起来，去重
        names = [n for n in prev.group.split(" / ") if n]
        if sec.group and sec.group not in names:
            names.append(sec.group)
        prev.group = " / ".join(names)

        # 朗读类：只留第一条的提示，其余清空 stem 避免重复标题
        if sec.structure_type in READ_LIKE:
            if prev.questions:
                prev.questions[0].stem = "朗读原文"
                prev.questions[0].kind = "read"
            for q in sec.questions:
                q.stem = ""
                q.kind = "read"
        prev.questions.extend(sec.questions)

        if not prev.error and sec.error:
            prev.error = sec.error
        if not prev.audio and sec.audio:
            prev.audio = sec.audio
        if not prev.image and sec.image:
            prev.image = sec.image
        if not prev.passage and sec.passage:
            prev.passage = sec.passage

    # 合并后规整朗读类：原文归一个有序列表，提示单独一块
    for sec in merged:
        if sec.structure_type in ("collector.read", "collector.word") and len(sec.questions) > 1:
            _tidy_read_section(sec)

    return merged


def _tidy_read_section(sec: Section) -> None:
    """
    把一堆零散的朗读条目整理成两块：原文列表 + 朗读提示。

    真实数据长这样（st1/st2/st3 三个 collector.read 包）：
        st1: value="The name of the Taihe Hall means ..."
             analyze="1. xxx</br>2. yyy</br>3. zzz"   ← 三句合在一起的朗读稿
        st2: value="The great building shows ..."     analyze=""
        st3: value="Many traditional Chinese wooden ..."  analyze=""

    坑：
      * value / analyze 里本身就带 "1. " "2. " 编号，前端用 <ol> 会双重编号
      * analyze 常常把 value 的内容又抄一遍，必须去重
    """
    import re as _re

    lines: list[str] = []
    tips: list[str] = []

    def strip_no(s: str) -> str:
        return _re.sub(r"^\s*\d+\s*[.、)．]\s*", "", s).strip()

    def push(bucket: list[str], text: str) -> None:
        for raw in str(text).split("\n"):
            piece = strip_no(raw)
            if piece and piece not in bucket:
                bucket.append(piece)

    for q in sec.questions:
        # 「中英对照」这类附加块不是原文，跳过（它的内容在 answers 里）
        stem = (q.stem or "").strip()
        if stem in ("中英对照", "关键句", "提示"):
            continue
        # 朗读题：正文在 note 里
        body = (q.note or "").strip()
        if not body and q.answers:
            # read-list / tip-list 已经是整理过的列表
            for a in q.answers:
                push(lines, a)
            continue
        if not body:
            body = stem
        if not body:
            continue
        is_tip = bool(q.note and stem and ("提示" in stem or "tips" in stem.lower()))
        push(tips if is_tip else lines, body)

    # passage 也收进原文（有时原文只在 passage 里）
    if sec.passage:
        for raw in str(sec.passage).split("\n"):
            piece = strip_no(raw)
            if piece and piece not in lines:
                lines.append(piece)

    sec.passage = ""     # 已经并入 lines，不再单独显示

    # 提示里与原文重复的、或只是原文集合的，全部丢掉
    joined = " ".join(lines).lower()
    tips = [t for t in tips
            if t.lower() not in joined and t.lower() not in ("", )]

    sec.questions = []
    if lines:
        sec.questions.append(Question(stem="朗读原文", answers=lines,
                                      kind="read-list", no=""))
    if tips:
        sec.questions.append(Question(stem="朗读提示", answers=tips,
                                      kind="tip-list", no=""))


def _load_section(base_url: str, content: dict) -> Section:
    """下载 + 解密 + 解析一个题型包"""
    group = str(content.get("group_name") or content.get("code_id") or "未命名题型")
    rel = content.get("url") or ""
    if not rel:
        return Section(group=group, structure_type="", error="这个题型没有资源地址")

    url = P.build_zip_url(base_url, rel)
    tag = _tag_for(url)
    cache_zip = store.cache_path("zip", tag + ".zip")
    cache_dir = store.cache_path("unzip", tag)

    try:
        data = P.fetch_zip(url, cache_zip)
    except Exception as e:
        return Section(group=group, structure_type="", error=f"下载失败: {e}")

    content_json = P.find_content_json(cache_dir)
    if not content_json:
        try:
            pwd = P.zip_password(data)
        except Exception as e:
            return Section(group=group, structure_type="", error=f"取密码失败: {e}")
        json_path = os.path.join(cache_dir, "content.json")
        if not os.path.exists(json_path):
            os.makedirs(cache_dir, exist_ok=True)
            try:
                P.unzip_to(data, pwd, cache_dir)
            except Exception as e:
                return Section(group=group, structure_type="", error=f"解压失败: {e}")
        content_json = P.find_content_json(cache_dir)

    if not content_json:
        return Section(group=group, structure_type="", error="资源包里没有 content.json")

    try:
        with open(content_json, "r", encoding="utf-8") as f:
            cj = json.load(f)
    except Exception as e:
        return Section(group=group, structure_type="", error=f"content.json 读取失败: {e}")

    sec = parse_content_json(cj, group=group)
    sec.group = group
    sec.tag = tag
    # real_id 是官方题目实体 ID：抓包拿到 entity_id 时靠它精确匹配
    real_id = str(content.get("real_id") or "").strip()
    if not real_id:
        real_id = str((cj.get("info") or {}).get("stid") or "").strip()
    sec.real_id = real_id or tag
    sec.code_id = str(content.get("code_id") or "")
    return sec


def parse_homework(name: str, cache_bust: bool = False,
                   homework_id: str = "") -> dict:
    """
    拉一份作业的全部题型并解析（并发下载）。

    查找顺序：
        1. 先查「待完成」列表（status=1，请求快）
        2. 没找到再查「全部历史」（status=2，48 份）
    因为用户可能点开任何一份历史作业看答案，不能只认待完成。
    优先用 homework_id 精确匹配（作业名可能重复，比如多个 Unit 5 C）。
    """
    st = store.load()
    token = ensure_token()
    if not token:
        return {"ok": False, "needLogin": True, "error": "还没登录"}

    pid = st.get("parent_account_id")
    if not pid:
        return {"ok": False, "error": "还没选年级"}

    ck = f"{homework_id or ''}::{name}"
    if not cache_bust and ck in _parsed_cache:
        return _parsed_cache[ck]

    # ── 依次在 todo / all 里找 ──
    target = None
    base_url = ""
    last_err: P.EtsError | None = None

    for scope_status in ("1", "2"):
        try:
            base_url, items = P.list_homeworks(token, pid, status=scope_status)
        except P.EtsError as e:
            last_err = e
            continue

        # 1) id 精确匹配
        if homework_id:
            for h in items:
                if h.id == str(homework_id):
                    target = h
                    break
            if target:
                break

        # 2) 名字完全相等
        for h in items:
            if h.name == name:
                target = h
                break
        if target:
            break

        # 3) 名字包含
        for h in items:
            if name and (name in h.name or h.name in name):
                target = h
                break
        if target:
            break

    if target is None:
        if last_err and last_err.code == 20004:
            store.update(token="")
            return {"ok": False, "needLogin": True, "error": "登录已过期"}
        return {"ok": False, "error": "没找到这份作业，刷新列表再看"}

    # 词汇训练（FirstColumnType=127）：不走资源包，直接调 g/homework/struct
    from . import vocab as _vocab
    if _vocab.is_vocab(target.raw):
        rid = str(target.raw.get("resource_id") or "239")
        payload = _vocab.parse_vocab(
            token, target.id, resource_id=rid, name=target.name, raw=target.raw)
        if payload.get("ok"):
            _parsed_cache[ck] = payload
        return payload

    # 同一份作业里可能有重复 url，按出现顺序编号，避免 index() 拿到错位置
    jobs: list[tuple[int, dict]] = list(enumerate(target.contents))

    sections: list[Section] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_load_section, base_url, c): i for i, c in jobs}
        ordered: dict[int, Section] = {}
        for fu in as_completed(futures):
            idx = futures[fu]
            try:
                ordered[idx] = fu.result()
            except Exception as e:
                c = target.contents[idx]
                ordered[idx] = Section(group=str(c.get("group_name") or "?"),
                                       structure_type="", error=str(e))
        sections = [ordered[i] for i in sorted(ordered)]

    sections = _merge_similar_sections(sections)

    payload = {
        "ok": True,
        "name": target.name,
        "homeworkId": target.id,
        "sections": [
            {
                "group": s.group,
                "type": s.structure_type,
                "typeLabel": s.type_label,
                "topic": s.topic,
                "passage": s.passage,
                "error": s.error,
                "tag": s.tag,
                "realId": s.real_id,
                "codeId": s.code_id,
                "audio": s.audio,
                "image": s.image,
                "questions": [
                    {
                        "no": q.no,
                        "stem": q.stem,
                        "kind": q.kind,
                        "note": q.note,
                        "answers": q.answers,
                        "answerCount": len(q.answers),
                        "options": [{"label": o.label, "text": o.text} for o in q.options],
                        "correct": q.correct_label(),
                        "audio": q.audio,
                        "image": q.image,
                    }
                    for q in s.questions
                ],
            }
            for s in sections
        ],
    }

    # 落本地题库（做题时纯离线查，不再占会话）
    try:
        meta = P.homework_payload(target)
        meta["account"] = st.get("selected_ecard_name") or ""
        # 状态用 _status_of（基于 pass 字段），不能用列表里的 need_redo
        try:
            info = P.homework_info(token, target.id,
                                   resource_id=str(target.raw.get("resource_id") or ""),
                                   parent_account_id=pid)
            meta.update({"point": info["point"],
                         "total": info["total"] or meta["total"],
                         "submit": info["submit"],
                         "pass": info["pass"]})
        except Exception:
            pass
        meta["status"], _ = _status_of(meta)
        bank.save_homework(meta, payload["sections"])
        payload["banked"] = True
    except Exception as e:
        payload["banked"] = False
        payload["bankError"] = str(e)[:120]

    _parsed_cache[ck] = payload
    return payload


# ─────────────────────────── 导出 ───────────────────────────
def to_text(payload: dict) -> str:
    if not payload.get("ok"):
        return payload.get("error", "导出失败")

    out: list[str] = [f"=== {payload['name']} ===", ""]
    for sec in payload["sections"]:
        out.append(f"─── [{sec['typeLabel']}] {sec['group']} ───")
        if sec.get("topic"):
            out.append(f"话题：{sec['topic']}")
        if sec.get("error"):
            out.append(f"! {sec['error']}")
            out.append("")
            continue

        for q in sec["questions"]:
            head = f"[{q['no']}] " if q["no"] else ""
            if q["stem"]:
                out.append(head + q["stem"])
            if q.get("note") and q["kind"] != "read":
                out.append(f"  ({q['note']})")

            if q["options"]:
                for o in q["options"]:
                    out.append(f"  {o['label']}. {o['text']}")
                if q["correct"]:
                    out.append(f"  ✓ 答案：{q['correct']}")
            elif q["kind"] == "read":
                out.append("  " + (q["note"] or ""))
            elif q["answers"]:
                if q.get("answerCount", 1) > 1:
                    out.append(f"  参考答案（共 {q['answerCount']} 条，按易说程度排序）：")
                    for i, a in enumerate(q["answers"], 1):
                        out.append(f"    {i}. {a}")
                else:
                    out.append("  ✓ 答案：" + q["answers"][0])
            out.append("")

        if sec.get("passage"):
            out.append("【听力原文】")
            out.append(sec["passage"])
            out.append("")

    return "\n".join(out)


def export_file(payload: dict) -> str | None:
    txt = to_text(payload)
    safe = "".join(ch for ch in payload.get("name", "homework")
                   if ch not in '\\/:*?"<>|').strip() or "homework"
    path = os.path.join(store.EXPORT_DIR, safe + ".txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    return path
