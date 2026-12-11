# -*- coding: utf-8 -*-
"""
批量同步 —— 一次登录把全部作业答案拉进本地题库。

这是方案 A 的核心：趁能登录时把答案全拉下来，
之后做题纯离线查库，不联网、不占会话，与 E听说 客户端天然共存。

用法：
    python sync_bank.py              同步待完成 + 已完成
    python sync_bank.py --all        同步全部 50 份
    python sync_bank.py --only-todo  只同步待完成
"""
from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from felocal import bank, protocol as P, service, store


def sync(scope: str = "all", workers: int = 4, verbose: bool = True) -> dict:
    st = store.load()
    token = service.ensure_token()
    if not token:
        return {"ok": False, "error": "还没登录，先在网页端登录一次"}

    pid = st.get("parent_account_id")
    if not pid:
        r = service._after_token(token)
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error") or "取账号失败"}
        st = store.load()
        pid = st.get("parent_account_id")

    try:
        base_url, items = P.list_homeworks(
            token, pid, status="2" if scope == "all" else "1")
    except P.EtsError as e:
        return {"ok": False, "error": f"{e.msg} (code={e.code})"}

    if verbose:
        print(f"待同步作业: {len(items)} 份")

    ok = fail = n_sec = n_q = 0
    errors = []

    def one(h):
        try:
            r = service.parse_homework(h.name, homework_id=h.id, cache_bust=False)
            if r.get("ok"):
                return (h, r, None)
            return (h, None, r.get("error") or "解析失败")
        except Exception as e:
            return (h, None, str(e)[:150])

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(one, h): h for h in items}
        for i, fu in enumerate(as_completed(futs), 1):
            h, r, err = fu.result()
            if err:
                fail += 1
                errors.append((h.name[:30], err))
                if verbose:
                    print(f"  [{i}/{len(items)}] ✗ {h.name[:40]} — {err}")
                continue
            ok += 1
            n_sec += len(r.get("sections") or [])
            n_q += sum(len(s.get("questions") or []) for s in (r.get("sections") or []))
            if verbose:
                print(f"  [{i}/{len(items)}] ✓ {h.name[:40]} "
                      f"({len(r.get('sections') or [])} 题型)")

    bank.set_meta("lastSync", int(time.time()))
    bank.set_meta("lastSyncScope", scope)
    s = bank.stats()
    if verbose:
        print()
        print(f"同步完成: 成功 {ok} / 失败 {fail}")
        print(f"题库现状: {s['homeworks']} 作业 / {s['sections']} 题型 / "
              f"{s['questions']} 题 / {s['sizeMB']} MB")
    return {"ok": True, "synced": ok, "failed": fail,
            "sections": n_sec, "questions": n_q, "bank": s, "errors": errors}


def main():
    args = sys.argv[1:]
    scope = "all" if "--all" in args else "todo"
    if "--only-todo" in args:
        scope = "todo"

    print("=" * 62)
    print(f" 同步题库（scope={scope}）")
    print("=" * 62)
    t0 = time.time()
    r = sync(scope)
    print()
    print(f"耗时 {time.time() - t0:.1f} 秒")
    if not r.get("ok"):
        print(f"✗ {r.get('error')}")
        return
    if r["errors"]:
        print("\n失败明细:")
        for name, err in r["errors"][:10]:
            print(f"  {name} — {err}")


if __name__ == "__main__":
    main()
