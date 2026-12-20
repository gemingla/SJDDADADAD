# -*- coding: utf-8 -*-
"""
本地题库 —— 把作业答案落盘到 SQLite，做题时纯离线查询。

为什么需要：
    网页端和 E听说 客户端是单会话（谁后登录谁独占），
    所以不能在客户端做题时用网页端查答案。
    解决办法：趁能登录时把答案全部拉下来存本地，
    做题时只查本地库，不联网、不占会话。

表结构：
    homework   作业元信息（id / name / 状态 / 分数 / 截止）
    section    题型包（real_id / 类型 / 资源包 tag）
    question   题目（real_id + order → 题干 / 选项 / 答案）

查询主键：
    (real_id, order)  —— real_id 是官方题目实体 ID，
    order 是包内第几题。OCR 识别到题干后按文本匹配，
    抓到 entity_id 时按 (real_id, order) 精确查。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _app_dir() -> str:
    """数据目录根：源码运行时是项目根，打包成 exe 后是 exe 所在目录"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(HERE)


DB_PATH = os.path.join(_app_dir(), "data", "bank.db")

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def _connect() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False,
                                    timeout=30)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA synchronous=NORMAL")
            _init_schema(_conn)
        return _conn


def _init_schema(c: sqlite3.Connection) -> None:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS homework (
        id            TEXT PRIMARY KEY,
        name          TEXT NOT NULL,
        account       TEXT,
        column_name   TEXT,
        unit          TEXT,
        status        TEXT,
        total         REAL,
        point         REAL,
        avg           REAL,
        end_ts        INTEGER,
        section_count INTEGER,
        fetched_at    INTEGER,
        groups_json   TEXT
    );

    CREATE TABLE IF NOT EXISTS section (
        real_id       TEXT PRIMARY KEY,
        homework_id   TEXT NOT NULL,
        seq           INTEGER,
        code_id       TEXT,
        group_name    TEXT,
        type_label    TEXT,
        tag           TEXT,
        audio         TEXT,
        image         TEXT,
        passage       TEXT,
        error         TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_section_hw ON section(homework_id);

    CREATE TABLE IF NOT EXISTS question (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        real_id       TEXT NOT NULL,
        ord           INTEGER NOT NULL,
        no            TEXT,
        stem          TEXT,
        stem_norm     TEXT,
        kind          TEXT,
        options_json  TEXT,
        answers_json  TEXT,
        correct       TEXT,
        note          TEXT,
        audio         TEXT,
        image         TEXT,
        UNIQUE(real_id, ord)
    );
    CREATE INDEX IF NOT EXISTS idx_q_real ON question(real_id, ord);

    CREATE TABLE IF NOT EXISTS meta (
        k TEXT PRIMARY KEY,
        v TEXT
    );
    """)


# ─────────────────────── 写入 ───────────────────────
def save_homework(meta: dict, sections: list[dict]) -> dict:
    """
    把一份作业（parse 结果 + 列表元信息）落盘。
    sections 是 service.parse_homework 返回的 sections 数组。
    """
    c = _connect()
    now = int(time.time())
    hw_id = str(meta.get("id") or meta.get("name") or "")

    n_sec = n_q = 0
    with _lock, c:
        c.execute("""
            INSERT INTO homework
              (id,name,account,column_name,unit,status,total,point,avg,
               end_ts,section_count,fetched_at,groups_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
              name=excluded.name, account=excluded.account,
              column_name=excluded.column_name, unit=excluded.unit,
              status=excluded.status, total=excluded.total,
              point=excluded.point, avg=excluded.avg, end_ts=excluded.end_ts,
              section_count=excluded.section_count,
              fetched_at=excluded.fetched_at, groups_json=excluded.groups_json
        """, (hw_id, meta.get("name") or "", meta.get("account") or "",
              meta.get("column") or "", meta.get("unit") or "",
              meta.get("status") or "", meta.get("total") or 0,
              meta.get("point") or 0, meta.get("avg") or 0,
              meta.get("end") or 0, len(sections), now,
              json.dumps(meta.get("groups") or [], ensure_ascii=False)))

        # 清掉旧的 section / question（重拉时覆盖）
        old = [r["real_id"] for r in c.execute(
            "SELECT real_id FROM section WHERE homework_id=?", (hw_id,))]
        for rid in old:
            c.execute("DELETE FROM question WHERE real_id=?", (rid,))
        c.execute("DELETE FROM section WHERE homework_id=?", (hw_id,))

        for si, sec in enumerate(sections):
            rid = str(sec.get("realId") or sec.get("real_id")
                      or sec.get("tag") or f"{hw_id}:{si}")
            c.execute("""
                INSERT INTO section
                  (real_id,homework_id,seq,code_id,group_name,type_label,
                   tag,audio,image,passage,error)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(real_id) DO UPDATE SET
                  homework_id=excluded.homework_id, seq=excluded.seq,
                  group_name=excluded.group_name,
                  type_label=excluded.type_label, tag=excluded.tag,
                  audio=excluded.audio, image=excluded.image,
                  passage=excluded.passage, error=excluded.error
            """, (rid, hw_id, si, sec.get("codeId") or "",
                  sec.get("group") or "", sec.get("typeLabel") or "",
                  sec.get("tag") or "", sec.get("audio") or "",
                  sec.get("image") or "", sec.get("passage") or "",
                  sec.get("error") or ""))
            n_sec += 1

            for qi, q in enumerate(sec.get("questions") or [], 1):
                opts = q.get("options") or []
                ans = q.get("answers") or []
                c.execute("""
                    INSERT INTO question
                      (real_id,ord,no,stem,stem_norm,kind,options_json,
                       answers_json,correct,note,audio,image)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(real_id,ord) DO UPDATE SET
                      no=excluded.no, stem=excluded.stem,
                      stem_norm=excluded.stem_norm, kind=excluded.kind,
                      options_json=excluded.options_json,
                      answers_json=excluded.answers_json,
                      correct=excluded.correct, note=excluded.note,
                      audio=excluded.audio, image=excluded.image
                """, (rid, qi, q.get("no") or "", q.get("stem") or "",
                      _norm(q.get("stem") or ""), q.get("kind") or "",
                      json.dumps(opts, ensure_ascii=False),
                      json.dumps(ans, ensure_ascii=False),
                      q.get("correct") or "", q.get("note") or "",
                      q.get("audio") or "", q.get("image") or ""))
                n_q += 1

    return {"homework": hw_id, "sections": n_sec, "questions": n_q}


def _norm(s: str) -> str:
    import re
    s = (s or "").lower().replace("’", "'").replace("‘", "'")
    s = re.sub(r"[^\w\s']", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


# ─────────────────────── 查询 ───────────────────────
def get_question(real_id: str, order: int) -> dict | None:
    """抓包拿到 (entity_id, order) 时的精确查询"""
    c = _connect()
    with _lock:
        r = c.execute(
            "SELECT * FROM question WHERE real_id=? AND ord=?",
            (str(real_id), int(order))).fetchone()
    return _row_to_q(r) if r else None


def get_by_real_id(real_id: str) -> list[dict]:
    """朗读题只有包级 ID，整包取出"""
    c = _connect()
    with _lock:
        rows = c.execute(
            "SELECT * FROM question WHERE real_id=? ORDER BY ord",
            (str(real_id),)).fetchall()
    return [_row_to_q(r) for r in rows]


def match_by_text(text: str, limit: int = 5,
                  homework_id: str = "") -> list[dict]:
    """
    OCR 识别到题干后做模糊匹配。
    返回 [{question, score}]，score 0~1。
    """
    from difflib import SequenceMatcher
    needle = _norm(text)
    if not needle:
        return []

    c = _connect()
    with _lock:
        if homework_id:
            rows = c.execute("""
                SELECT q.*, s.group_name, s.type_label, s.homework_id
                FROM question q JOIN section s ON s.real_id=q.real_id
                WHERE s.homework_id=?
            """, (homework_id,)).fetchall()
        else:
            rows = c.execute("""
                SELECT q.*, s.group_name, s.type_label, s.homework_id
                FROM question q JOIN section s ON s.real_id=q.real_id
            """).fetchall()

    nw = set(needle.split())
    out = []
    for r in rows:
        hay = r["stem_norm"] or ""
        if not hay:
            continue
        hw = set(hay.split())
        jac = len(nw & hw) / len(nw | hw) if (nw and hw) else 0
        if hay in needle:
            jac = 1.0
        seq = SequenceMatcher(None, needle, hay).ratio()
        sc = max(jac * 1.15, seq)
        if sc > 0.3:
            q = _row_to_q(r)
            q["group"] = r["group_name"]
            q["typeLabel"] = r["type_label"]
            q["homeworkId"] = r["homework_id"]
            out.append((sc, q))

    out.sort(key=lambda x: x[0], reverse=True)
    return [{"score": round(s, 3), **q} for s, q in out[:limit]]


def _row_to_q(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in ("options_json", "answers_json"):
        v = d.pop(k, None)
        d[k.replace("_json", "")] = json.loads(v) if v else []
    return d


def list_homeworks() -> list[dict]:
    c = _connect()
    with _lock:
        rows = c.execute("""
            SELECT id,name,status,total,point,avg,end_ts,section_count,
                   column_name,unit,fetched_at
            FROM homework ORDER BY end_ts DESC
        """).fetchall()
    return [dict(r) for r in rows]


def stats() -> dict:
    c = _connect()
    with _lock:
        hw = c.execute("SELECT COUNT(*) n FROM homework").fetchone()["n"]
        sec = c.execute("SELECT COUNT(*) n FROM section").fetchone()["n"]
        q = c.execute("SELECT COUNT(*) n FROM question").fetchone()["n"]
        last = c.execute(
            "SELECT MAX(fetched_at) t FROM homework").fetchone()["t"]
    size = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
    return {"homeworks": hw, "sections": sec, "questions": q,
            "lastFetch": last or 0, "sizeMB": round(size / 1024 / 1024, 2)}


def set_meta(k: str, v) -> None:
    c = _connect()
    with _lock, c:
        c.execute("INSERT INTO meta(k,v) VALUES(?,?) "
                  "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                  (k, json.dumps(v, ensure_ascii=False)))


def get_meta(k: str, default=None):
    c = _connect()
    with _lock:
        r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    if not r:
        return default
    try:
        return json.loads(r["v"])
    except Exception:
        return default


def clear_all() -> None:
    c = _connect()
    with _lock, c:
        c.execute("DELETE FROM question")
        c.execute("DELETE FROM section")
        c.execute("DELETE FROM homework")
