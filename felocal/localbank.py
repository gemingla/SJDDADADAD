# -*- coding: utf-8 -*-
"""
从 E听说 本地资源包直接构建题库（离线、零登录）。

独立桌面版首次运行时调用：扫描 %APPDATA%\\ETS 下所有 content_*/
content.json，解析后写入 data/bank.db，供左侧列表与搜索使用。

不联网、不登录、不占会话。
"""
from __future__ import annotations

from . import bank, localpack


def build_from_local(verbose: bool = False) -> dict:
    """把本地所有资源包按 set 聚合，写进题库。返回统计。"""
    by_set = localpack.packs_by_set()
    n_set = n_sec = n_q = 0

    for sid, packs in by_set.items():
        packs = sorted(
            packs,
            key=lambda x: int(x["realId"]) if x["realId"].isdigit() else 0)
        sections = []
        for p in packs:
            d = localpack.parse_pack(p["path"])
            if not d:
                continue
            qs = d.get("questions") or []
            if not qs:
                continue
            sections.append({
                "realId": str(d.get("realId") or p["realId"]),
                "codeId": "",
                "group": d.get("typeLabel") or d.get("type") or "",
                "typeLabel": d.get("typeLabel") or "",
                "tag": "",
                "audio": d.get("audio") or "",
                "image": d.get("image") or "",
                "passage": d.get("passage") or d.get("topic") or "",
                "error": d.get("error") or "",
                "questions": qs,
            })
            n_q += len(qs)
        if not sections:
            continue

        # 用第一份题型名做标题的一部分
        types = []
        for s in sections:
            t = s.get("typeLabel") or ""
            if t and t not in types:
                types.append(t)
        name = f"本地 · {sid} · {' / '.join(types[:2])[:24]}"

        bank.save_homework(
            {
                "id": f"local:{sid}",
                "name": name[:60],
                "status": "本地",
            },
            sections,
        )
        n_set += 1
        n_sec += len(sections)

    if verbose:
        print(f"localbank: {n_set} 套 / {n_sec} 节 / {n_q} 题")
    return {"ok": True, "sets": n_set, "sections": n_sec, "questions": n_q}
