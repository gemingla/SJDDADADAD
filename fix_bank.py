# -*- coding: utf-8 -*-
"""
修正题库里的状态字段 + 朗读题呈现方式。

问题 1：状态全是「待重做」
    同步时 homework_payload 用的还是旧判定（need_redo），
    应该用 _status_of（基于 pass 字段）。

问题 2：朗读题的「原文」被当成答案
    collector.read / collector.word 是朗读题，没有标准答案，
    原文应该作为「朗读材料」显示，不是「答案」。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from felocal import bank, protocol as P, service, store


def fix_status():
    """用正确的判定逻辑重算所有作业状态"""
    st = store.load()
    token = service.ensure_token()
    if not token:
        print("未登录，跳过状态修正")
        return 0
    pid = st.get("parent_account_id")
    if not pid:
        return 0

    try:
        _, items = P.list_homeworks(token, pid, status="2")
    except Exception as e:
        print(f"拉列表失败: {e}")
        return 0

    c = bank._connect()
    n = 0
    for h in items:
        meta = P.homework_payload(h)
        try:
            info = P.homework_info(token, h.id,
                                   resource_id=str(h.raw.get("resource_id") or ""),
                                   parent_account_id=pid)
            meta.update({
                "point": info["point"],
                "total": info["total"] or meta["total"],
                "avgRatio": info["avgRatio"],
                "submit": info["submit"],
                "pass": info["pass"],
            })
        except Exception:
            continue
        status, kind = service._status_of(meta)
        c.execute("UPDATE homework SET status=?, point=?, total=? WHERE id=?",
                  (status, meta["point"], meta["total"], str(h.id)))
        n += 1
    c.commit()
    return n


def fix_read_type():
    """
    把朗读题的 kind 从 read-list/read 改成 read_material，
    前端据此用「朗读材料」样式而不是「答案」样式。
    """
    c = bank._connect()
    n = c.execute("""
        UPDATE question SET kind='read_material'
        WHERE kind IN ('read-list','read','tip-list')
    """).rowcount
    c.commit()
    return n


def main():
    print("=" * 56)
    print(" 修正题库")
    print("=" * 56)

    n = fix_read_type()
    print(f"✓ 朗读题标记为 read_material: {n} 条")

    n = fix_status()
    print(f"✓ 状态重算: {n} 份作业")

    print()
    s = bank.stats()
    print(f"题库: {s['homeworks']} 作业 / {s['sections']} 题型 / {s['questions']} 题")

    # 状态分布
    c = bank._connect()
    rows = c.execute("SELECT status, COUNT(*) n FROM homework "
                     "GROUP BY status").fetchall()
    print("状态分布:")
    for r in rows:
        print(f"   {r['status'] or '(空)':10s} {r['n']}")


if __name__ == "__main__":
    main()
