# -*- coding: utf-8 -*-
"""状态存储：登录态、账号选择、作业缓存。全部落在本机。"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.path.dirname(HERE), "data")
STATE_FILE = os.path.join(DATA_DIR, "state.json")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
EXPORT_DIR = os.path.join(DATA_DIR, "export")

_lock = threading.RLock()

for d in (DATA_DIR, CACHE_DIR, EXPORT_DIR):
    os.makedirs(d, exist_ok=True)


def load() -> dict:
    with _lock:
        if not os.path.exists(STATE_FILE):
            return {}
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}


def save(st: dict) -> None:
    with _lock:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
        try:
            os.chmod(STATE_FILE, 0o600)
        except Exception:
            pass


def update(**kv: Any) -> dict:
    with _lock:
        st = load()
        st.update(kv)
        save(st)
        return st


def clear_auth() -> dict:
    with _lock:
        st = load()
        for k in ("token", "password", "parent_account_id",
                  "selected_ecard_id", "selected_ecard_name"):
            st.pop(k, None)
        save(st)
        return st


def cache_path(*parts: str) -> str:
    p = os.path.join(CACHE_DIR, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


# ─────────────────── 悬浮窗共享状态 ───────────────────
# Web 端选中某题 → 写这里；overlay.py 轮询读这里
_overlay: dict = {}
_overlay_lock = threading.RLock()


def set_overlay(payload: dict) -> None:
    with _overlay_lock:
        _overlay.clear()
        _overlay.update(payload)


def get_overlay() -> dict:
    with _overlay_lock:
        return dict(_overlay)


def clear_overlay() -> None:
    with _overlay_lock:
        _overlay.clear()


# ─────────────────── 自动跟随（OCR）状态 ───────────────────
# 网页点「开始做题」→ 置 running=True；overlay 侧轮询触发 OCR
_follow: dict = {"running": False, "threshold": 0.42, "interval": 2.5,
                 "lastIndex": -1, "lastScore": 0.0, "lastAt": 0,
                 "hits": 0, "misses": 0, "error": ""}
_follow_lock = threading.RLock()


def set_follow(**kv) -> dict:
    with _follow_lock:
        _follow.update(kv)
        return dict(_follow)


def get_follow() -> dict:
    with _follow_lock:
        return dict(_follow)
