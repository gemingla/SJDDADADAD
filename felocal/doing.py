# -*- coding: utf-8 -*-
"""
「是否在做题」的可靠判据。

实测结论：
    * atime 不可靠 —— NTFS 延迟更新，122/123 个包都是同一时刻
    * mtime 是解压时间（28 天前），不能反映当前状态
    * 资源包 mtime 全是 40419 分钟前 = 28 天前

所以改用进程内存里的信号：
    只有真正进入做题页时，ETSShell 内存里才会出现
    g/set/ppr-res 请求体（含 entity_id + order）。
    停在作业列表页时没有。

补充判据：
    * batch 里的 entity_id 是「当前正在加载/显示」的题
    * 如果内存里只有 homework_id 没有 entity_id → 在列表页
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import re
import subprocess
import sys
import time
from collections import Counter

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_READABLE = 0x02 | 0x04 | 0x08 | 0x20 | 0x40
PAGE_GUARD = 0x100


class MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


def ets_pids():
    """纯 Win32 枚举 PID —— 不调 PowerShell，零弹窗"""
    try:
        from .screen_ocr import _enum_pids_by_name
        return _enum_pids_by_name("ETSShell")
    except Exception:
        return []


def open_proc(pid):
    return kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
                                False, pid) or None


def regions(h):
    mbi = MBI()
    addr, out = 0, []
    while True:
        if kernel32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                   ctypes.sizeof(mbi)) == 0:
            break
        size = mbi.RegionSize
        if size == 0:
            break
        if (mbi.State == MEM_COMMIT and (mbi.Protect & PAGE_READABLE)
                and not (mbi.Protect & PAGE_GUARD)):
            out.append((mbi.BaseAddress or 0, size))
        addr = (mbi.BaseAddress or 0) + size
        if addr > 0x7FFFFFFF0000:
            break
    return out


def read(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t(0)
    if kernel32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size,
                                  ctypes.byref(got)):
        return buf.raw[:got.value]
    return b""


# 做题页标志：ppr-res 请求体（带 entity_id + order）
RE_PPR_RES = re.compile(rb'g/set/ppr-res')
RE_BATCH = re.compile(rb'"batch"\s*:\s*\[\s*\{\s*"entity_id"\s*:\s*"?(\d{4,8})"?'
                      rb'\s*,\s*"order"\s*:\s*"?(\d{1,2})"?')
RE_ENTITY = re.compile(rb'"entity_id"\s*:\s*"?(\d{4,8})"?')
RE_HW_ID = re.compile(rb'"homework_id"\s*:\s*"?(\d{6,12})"?')
# 列表页标志
RE_LIST = re.compile(rb'g/homework/list|/m/homework/list')


def probe(max_mb: int = 260) -> dict:
    """
    返回：
      {doing: bool, entityId, order, homeworkId, reason, signals}
    """
    pids = ets_pids()
    if not pids:
        return {"doing": False, "reason": "E听说 未运行", "signals": {}}

    procs = []
    for pid in pids:
        h = open_proc(pid)
        if not h:
            continue
        try:
            regs = regions(h)
            procs.append((pid, sum(s for _, s in regs), h, regs))
        except Exception:
            pass
    if not procs:
        return {"doing": False, "reason": "进程打不开（需要管理员权限）",
                "signals": {}}

    procs.sort(key=lambda x: -x[1])

    sig = {"ppr_res": 0, "batch": [], "entity": Counter(), "hw": Counter(),
           "list": 0}
    scanned = 0
    for pid, total, h, regs in procs[:3]:
        for addr, size in regs:
            if size > 48 * 1024 * 1024 or scanned > max_mb * 1024 * 1024:
                continue
            data = read(h, addr, size)
            if not data:
                continue
            scanned += len(data)

            sig["ppr_res"] += data.count(RE_PPR_RES)
            sig["list"] += data.count(RE_LIST)
            for m in RE_BATCH.finditer(data):
                sig["batch"].append((m.group(1).decode(), m.group(2).decode()))
            for m in RE_ENTITY.finditer(data):
                sig["entity"][m.group(1).decode()] += 1
            for m in RE_HW_ID.finditer(data):
                sig["hw"][m.group(1).decode()] += 1

    # 判据：batch 里同时有 entity_id 和 order → 正在做题页
    batch = sig["batch"]
    if batch:
        eid, order = Counter(batch).most_common(1)[0][0]
        return {
            "doing": True,
            "entityId": eid,
            "order": int(order) if order.isdigit() else 1,
            "homeworkId": sig["hw"].most_common(1)[0][0] if sig["hw"] else "",
            "reason": "内存里有 ppr-res 做题请求",
            "signals": {"ppr_res": sig["ppr_res"], "batch": len(batch),
                        "list": sig["list"]},
        }

    # 有 entity_id 但没 batch（可能刚退出做题页）
    if sig["entity"]:
        eid = sig["entity"].most_common(1)[0][0]
        return {
            "doing": False,
            "entityId": eid,
            "reason": "内存里残留 entity_id，但已不在做题页",
            "signals": {"ppr_res": sig["ppr_res"], "entity": dict(sig["entity"]),
                        "list": sig["list"]},
        }

    return {
        "doing": False,
        "reason": "内存里没有做题请求（停在作业列表或首页）",
        "signals": {"ppr_res": sig["ppr_res"], "list": sig["list"],
                    "hw": dict(sig["hw"])},
    }


if __name__ == "__main__":
    r = probe()
    print("=" * 58)
    print("正在做题:", "✓ 是" if r["doing"] else "✗ 否")
    print("原因:", r.get("reason"))
    if r.get("entityId"):
        print(f"entity_id: {r['entityId']}  order: {r.get('order')}")
    if r.get("homeworkId"):
        print(f"homework_id: {r['homeworkId']}")
    print()
    print("信号:")
    for k, v in (r.get("signals") or {}).items():
        print(f"   {k:10s} {v}")
