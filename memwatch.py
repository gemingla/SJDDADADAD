# -*- coding: utf-8 -*-
"""
内存守护 —— 以管理员身份常驻，持续写「当前题目」到文件。

为什么需要单独一个提权进程：
    读 E听说 内存需要管理员权限，而主程序（desk.py / app.py）
    跑在普通权限下。

    所以由本进程负责读，写到 data/current_qid.json，
    主程序只需读文件即可。

用法：
    python run_memwatch_admin.py     （弹一次 UAC，之后常驻）
"""
from __future__ import annotations

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from felocal import memread  # noqa: E402

OUT = os.path.join(HERE, "data", "current_qid.json")
INTERVAL = 0.5


def write_result(r: dict) -> None:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False)
    os.replace(tmp, OUT)          # 原子替换，避免主程序读到半个文件


def main():
    once = "--once" in sys.argv
    verbose = "--verbose" in sys.argv or once

    if verbose:
        print(f"内存守护启动（{INTERVAL}s）")
        print(f"输出: {OUT}")
        print()

    last_key = None
    while True:
        try:
            r = memread.probe()
            key = (r.get("entityId"), r.get("order"), r.get("reason"))

            # 变化时写文件（省磁盘 IO）
            if key != last_key or r.get("ok"):
                write_result(r)
                last_key = key
                if verbose and r.get("ok"):
                    print(f"[{time.strftime('%H:%M:%S')}] "
                          f"entity_id={r['entityId']} order={r['order']} "
                          f"{r.get('ms')}ms/{r.get('scannedMB')}MB")
        except Exception as e:
            if verbose:
                print(f"[{time.strftime('%H:%M:%S')}] 出错: {e}")

        if once:
            return
        time.sleep(INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n内存守护已退出")
