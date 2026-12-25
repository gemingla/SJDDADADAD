# -*- coding: utf-8 -*-
"""
词汇训练作业（FirstColumnType.VocabularyModule = 127，set_type = 6）支持。

特点：
  * 没有 set_id，不走本地 ZIP 资源包（contents 为空）
  * 题目与答案直接由接口 g/homework/struct 一次返回
  * 成绩查询走 g/homework/score-detail
  * 提交走 g/homework/score-sync（官方前端逻辑已整理，供参考）
"""
from __future__ import annotations

import json
import time

from . import bank, protocol as P, store

FIRST_COLUMN_VOCAB = 127


def is_vocab(raw: dict) -> bool:
    """判断一个作业列表项是不是词汇训练作业"""
    try:
        return int(raw.get("first_column_id") or 0) == FIRST_COLUMN_VOCAB
    except (TypeError, ValueError):
        return False


def _parse_options(raw_opt) -> list[dict]:
    """option 字段是 JSON 字符串：[{"option_name":"A","option_value":"..."}]"""
    opts = []
    if not raw_opt:
        return opts
    try:
        arr = json.loads(raw_opt) if isinstance(raw_opt, str) else raw_opt
    except Exception:
        return opts
    if not isinstance(arr, list):
        return opts
    for o in arr:
        if isinstance(o, dict):
            lb = str(o.get("option_name") or o.get("label") or "")
            tx = str(o.get("option_value") or o.get("text") or "")
            opts.append({"label": lb, "text": tx})
    return opts


def _to_question(q: dict, idx: int) -> dict:
    content = str(q.get("content") or "").strip()
    translate = str(q.get("translate") or "").strip()
    phonics = str(q.get("phonics") or "").strip()
    tname = str(q.get("type_name") or "词汇训练").strip()
    ans = str(q.get("answer") or "").strip()
    opts = _parse_options(q.get("option"))
    eg = str(q.get("eg") or "").strip()

    # 题干与答案组织成 FeLocal 通用展示格式
    if tname == "英译中":
        stem = f"{content}" + (f"  {phonics}" if phonics else "")
        note = f"释义：{translate}" if translate else ""
    elif tname == "中译英":
        stem = translate or content
        note = f"音标：{phonics}" if phonics else ""
    else:
        stem = content or translate or f"第 {idx + 1} 题"
        note = translate if translate and translate != stem else ""
        if phonics:
            note = (note + "  " + phonics).strip()

    if eg:
        note = (note + "\n例句：" + eg).strip() if note else f"例句：{eg}"

    # correct 字母或文本都能兼容（web 端用 correct 匹配 option.label）
    correct = ans
    answers = [ans] if ans else []
    # 把答案的完整释义也放进 answers，方便直接看
    for o in opts:
        if o["label"].upper() == ans.upper():
            answers = [f"{ans}. {o['text']}"]
            break
    if not opts and translate:
        answers = [translate] if translate != content else [content]

    return {
        "no": str(idx + 1),
        "stem": stem,
        "kind": "choice" if opts else "fill",
        "note": note,
        "answers": answers,
        "answerCount": len(answers),
        "options": opts,
        "correct": correct,
        "audio": q.get("audio_url") or "",
        "image": "",
    }


def parse_vocab(token: str, homework_id: str, resource_id: str = "239",
                name: str = "", raw: dict | None = None) -> dict:
    """拉一份词汇训练作业的完整题目与答案，并落本地题库"""
    raw = raw or {}
    rid = str(resource_id or raw.get("resource_id") or "239")
    params = dict(P.BASE_PARAMS)
    params.update({
        "token": token,
        "id": int(homework_id),
        "homework_id": int(homework_id),
        "resource_id": rid,
    })
    resp = P.api("g/homework/struct", params)
    if resp.get("code") != 0 or not resp.get("body"):
        return {"ok": False,
                "error": f"词汇训练接口返回 {resp.get('code')}: {resp.get('msg') or ''}"}

    b = resp["body"] or {}
    wq = b.get("word_question") or []
    sections = []

    # word_question 按题型分组（一般全是一种题型，保险起见按 type_name 聚合保持顺序）
    groups: list[tuple[str, list[dict]]] = []
    for q in wq:
        t = str(q.get("type_name") or "词汇训练")
        if groups and groups[-1][0] == t:
            groups[-1][1].append(q)
        else:
            groups.append((t, [q]))

    for gi, (t, qs) in enumerate(groups):
        sections.append({
            "group": t,
            "type": "vocab",
            "typeLabel": t,
            "topic": "",
            "passage": f"共 {len(qs)} 题 · 词汇训练（无需麦克风/无需本地资源包）",
            "error": "",
            "tag": f"vocab_{gi + 1}",
            "realId": f"vocab_{homework_id}_{gi + 1}",
            "codeId": "",
            "audio": "",
            "image": "",
            "questions": [_to_question(q, i) for i, q in enumerate(qs)],
        })

    # 顺带记录 lvread_question（朗读单词/句子阶段，如有）
    lv = b.get("lvread_question") or []
    if lv:
        sections.append({
            "group": "朗读",
            "type": "vocab",
            "typeLabel": "词汇朗读",
            "topic": "",
            "passage": "按原文发音朗读下列单词",
            "error": "",
            "tag": f"vocab_{len(groups) + 1}",
            "realId": f"vocab_{homework_id}_lv",
            "codeId": "",
            "audio": "",
            "image": "",
            "questions": [_to_question(q, i) for i, q in enumerate(lv)],
        })

    name = name or raw.get("name") or "词汇训练"
    payload = {
        "ok": True,
        "name": name,
        "homeworkId": str(homework_id),
        "isVocab": True,
        "sections": sections,
    }

    # 落本地题库（桌面独立版也能查到）
    try:
        meta = {
            "id": str(homework_id),
            "name": name,
            "status": "词汇训练",
            "total": 100,
            "point": 0,
            "end": int(raw.get("end") or 0),
        }
        try:
            info = P.homework_info(token, str(homework_id), resource_id=rid)
            meta.update({"point": info.get("point", 0),
                         "total": info.get("total") or 100})
        except Exception:
            pass
        bank.save_homework(meta, sections)
        payload["banked"] = True
    except Exception as e:
        payload["banked"] = False
        payload["bankError"] = str(e)[:120]

    return payload


def score_detail(token: str, homework_id: str, resource_id: str = "239") -> dict:
    """词汇作业成绩详情 g/homework/score-detail"""
    p = dict(P.BASE_PARAMS)
    p.update({"token": token, "homework_id": int(homework_id),
              "resource_id": str(resource_id or "239")})
    return P.api("g/homework/score-detail", p)


def score_info(token: str, homework_id: str, resource_id: str = "239") -> dict:
    """词汇作业的分数信息（从 score-detail 换算成百分制 point / total / pass）"""
    try:
        b = (score_detail(token, homework_id, resource_id).get("body") or {})
    except Exception:
        return {}
    details = b.get("details") or []
    d0 = details[0] if details and isinstance(details[0], dict) else b
    if not isinstance(d0, dict) or d0.get("score_rate") is None:
        return {}
    rate = float(d0.get("score_rate") or 0)
    return {
        "point": round(rate * 100, 1),
        "total": 100,
        "avgRatio": rate,
        "pass": int(d0.get("pass") if d0.get("pass") is not None else (1 if rate > 0 else 0)),
        "useTime": d0.get("use_time") or 0,
        "complete": round(float(d0.get("complete_rate") or 0) * 100),
    }


def sync_to_bank() -> dict:
    """
    把账号里所有词汇训练作业（待完成 + 历史）拉下来写入本地题库 bank.db。
    供桌面独立版使用——词汇作业没有本地 ZIP 资源包，纯本地扫描扫不到。
    """
    from . import service
    st = store.load()
    token = st.get("token") or ""
    phone = st.get("phone") or ""
    pwd = st.get("password") or ""
    if not token and phone and pwd:
        service.login_password(phone, pwd)
        token = store.load().get("token") or ""
    if not token:
        return {"ok": False, "error": "未登录，请先配置账号"}

    pid = st.get("parent_account_id")
    found = {}
    for status in ("1", "2"):
        try:
            _, items = P.list_homeworks(token, pid, status=status)
        except P.EtsError as e:
            if e.code == 20004 and phone and pwd:
                service.login_password(phone, pwd)
                token = store.load().get("token") or ""
                try:
                    _, items = P.list_homeworks(token, pid, status=status)
                except Exception:
                    continue
            else:
                continue
        for h in items:
            if is_vocab(h.raw):
                found[str(h.id)] = h

    ok_n = 0
    for hid, h in found.items():
        rid = str(h.raw.get("resource_id") or "239")
        r = parse_vocab(token, hid, resource_id=rid, name=h.name, raw=h.raw)
        if r.get("ok"):
            si = score_info(token, hid, rid)
            if si.get("point"):
                try:
                    c = bank._connect()
                    c.execute("UPDATE homework SET point=?, total=?, status=? WHERE id=?",
                              (si["point"], si["total"], "已完成", str(hid)))
                    c.commit()
                except Exception:
                    pass
            ok_n += 1

    return {"ok": True, "count": len(found), "banked": ok_n}


# ─────────────────────────── 一键完成 ───────────────────────────

# 可纯 API 作答的题型（不需要麦克风录音）：
#   19 英译中 / 20 中译英 / 6 听音选词 —— 选择题，choose=选项字母
#   18 拼写 / 21 首字母拼写 —— 拼写题（同样不需要麦克风）
# 17 单词朗读 —— 必须录音走 ISE 评测，不在纯 API 范围内
CHOICE_QTYPES = (19, 20, 6)
SPELL_QTYPES = (18, 21)


def _build_detail_for(q: dict) -> dict | None:
    """按官方前端格式生成单题 detail；遇到需录音的题型返回 None"""
    qid = q.get("id")
    wid = q.get("word_id")
    qt = int(q.get("question_type") or 0)
    ans = str(q.get("answer") or "").strip()
    opts = _parse_options(q.get("option"))

    if qt in CHOICE_QTYPES:
        choose = ans
        if not choose and opts:
            # 没有字母 answer 时按文本匹配
            target = q.get("translate") or q.get("content") or ""
            for o in opts:
                if o["text"] == target:
                    choose = o["label"]
                    break
        if not choose:
            return None
        score_detail = json.dumps({"choose": choose, "score": 100},
                                  ensure_ascii=False, separators=(",", ":"))
        return {
            "word_id": wid,
            "question_id": qid,
            "score_rate": 1,
            "score_detail": score_detail,
        }

    if qt in SPELL_QTYPES:
        text = str(q.get("content") or "").strip()
        if not text:
            return None
        score_detail = json.dumps({"choose": text, "score": 100},
                                  ensure_ascii=False, separators=(",", ":"))
        return {
            "word_id": wid,
            "question_id": qid,
            "score_rate": 1,
            "score_detail": score_detail,
        }

    # question_type == 17 等朗读题：不能纯 API 答
    return None


def _token_and_login() -> tuple[str, str]:
    """返回 (token, phone)；过期时用保存的密码重登"""
    st = store.load()
    token = st.get("token") or ""
    if token:
        return token, str(st.get("phone") or "")
    from . import service
    r = service.login_password(st["phone"], st["password"])
    return (store.load().get("token") or ""), str(st.get("phone") or "")


def complete_vocab(homework_id: str, resource_id: str = "239") -> dict:
    """
    一键完成词汇训练作业：全部按正确答案提交 g/homework/score-sync。

    返回 {ok, homework_id, name, count, total, point, scoreRate, complete, pass, ...}
    """
    import hashlib
    from . import service

    hid = str(homework_id or "").strip()
    if not hid.isdigit():
        return {"ok": False, "error": "作业 ID 无效"}
    rid = str(resource_id or "239")
    name = ""

    token, phone = _token_and_login()
    if not token:
        return {"ok": False, "error": "未登录，请先登录或重启客户端"}

    # 拉题目结构（带一次 token 过期重登）
    for attempt in range(2):
        r = P.api("g/homework/struct", dict(
            P.BASE_PARAMS, token=token, id=int(hid),
            homework_id=int(hid), resource_id=rid))
        if r.get("code") == 20004 and attempt == 0:
            service.login_password(phone, store.load().get("password") or "")
            token = store.load().get("token") or ""
            continue
        break

    if r.get("code") != 0 or not r.get("body"):
        return {"ok": False,
                "error": f"拉取题目失败 ({r.get('code')}): {r.get('msg') or ''}"}

    b = r["body"] or {}
    wq = b.get("word_question") or []
    if not wq:
        return {"ok": False, "error": "这份作业没有词汇题目"}

    ct = time.strftime("%Y-%m-%d %H:%M:%S")
    detail = []
    skipped = []
    for q in wq:
        d = _build_detail_for(q)
        if d:
            d["client_time"] = ct
            detail.append(d)
        else:
            skipped.append(f"{q.get('type_name')}:{q.get('content')}")

    if not detail:
        return {"ok": False,
                "error": "这份作业全是需要录音的题型，暂不支持纯接口一键完成"}

    # 开启作答会话（官方流程 checkstart）
    try:
        P.api("g/homework/checkstart",
              dict(P.BASE_PARAMS, token=token, homework_id=int(hid)))
    except Exception:
        pass

    # seq_id 与官方一致：md5(phone + homework_id + ISO时间) 前16位
    import datetime
    iso = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
    seq_id = hashlib.md5(f"{phone}{hid}{iso}".encode("utf-8")).hexdigest()[:16]

    payload = dict(P.BASE_PARAMS)
    payload.update({
        "token": token,
        "homework_id": int(hid),
        "resource_id": rid,
        "type": 6,                 # 官方词汇做题提交固定 type=6
        "use_time": max(60, len(detail) * 4),
        "mark_service": 1,
        "seq_id": seq_id,
        "detail": detail,
    })
    sr = P.api("g/homework/score-sync", payload)

    # token 过期重试一次
    if sr.get("code") == 20004:
        service.login_password(phone, store.load().get("password") or "")
        token = store.load().get("token") or ""
        payload["token"] = token
        sr = P.api("g/homework/score-sync", payload)

    if sr.get("code") != 0:
        return {"ok": False,
                "error": f"提交失败 ({sr.get('code')}): {sr.get('msg') or ''}",
                "raw": sr}
    sb = sr.get("body") or {}

    # 回读成绩：词汇训练的成绩在 g/homework/score-detail（不在 m/homework/info）
    sratio = sb.get("score_rate") if isinstance(sb, dict) else None
    complete = (round(float(sb.get("complete_rate") or 0) * 100)
                if isinstance(sb, dict) else None)
    pass_flag = sb.get("pass") if isinstance(sb, dict) else None
    point = None
    try:
        sd = score_detail(token, hid, rid).get("body") or {}
        details = sd.get("details") or []
        d0 = details[0] if details and isinstance(details[0], dict) else sd
        if isinstance(d0, dict):
            if d0.get("score_rate") is not None:
                sratio = float(d0["score_rate"])
            if d0.get("complete_rate") is not None:
                complete = round(float(d0["complete_rate"]) * 100)
            if d0.get("pass") is not None:
                pass_flag = d0.get("pass")
    except Exception:
        pass
    if sratio is not None:
        point = round(float(sratio) * 100, 1)
    total = 100

    # 同步刷新本地题库状态（桌面版也能显示 100 分）
    try:
        info_meta = {
            "id": str(homework_id),
            "name": name or f"词汇训练 {homework_id}",
            "status": "已完成" if complete == 100 or point else "词汇训练",
            "total": 100,
            "point": point or 0,
        }
        cur = bank._connect()
        row = cur.execute("SELECT name FROM homework WHERE id=?",
                          (str(homework_id),)).fetchone()
        if row and not name:
            info_meta["name"] = row["name"]
            payload_name = row["name"]
        else:
            payload_name = name
        if complete is not None or point is not None:
            cur.execute("UPDATE homework SET point=?, total=?, status=? WHERE id=?",
                        (info_meta["point"], 100, info_meta["status"], str(homework_id)))
            cur.commit()
    except Exception:
        pass

    # 清掉 parse 缓存让网页下次点开是新状态
    try:
        service._parsed_cache.clear()
    except Exception:
        pass

    return {
        "ok": True,
        "homework_id": hid,
        "name": name,
        "count": len(detail),
        "total": len(wq),
        "skipped": skipped,
        "point": point,
        "scoreRate": sratio,
        "complete": complete,
        "pass": pass_flag,
        "error": "",
    }
