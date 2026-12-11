# -*- coding: utf-8 -*-
"""提权运行 doing.py（只读内存）"""
import ctypes
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "data", "capture", "doing_result.txt")


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() == 1
    except Exception:
        return False


def main():
    if is_admin():
        from felocal import doing
        r = doing.probe()
        lines = [
            "正在做题: " + ("是" if r["doing"] else "否"),
            "原因: " + str(r.get("reason")),
            "entity_id: %s  order: %s" % (r.get("entityId"), r.get("order")),
            "homework_id: %s" % r.get("homeworkId"),
            "信号: %s" % (r.get("signals"),),
        ]
        out = "\n".join(lines)
        print(out)
        with open(LOG, "w", encoding="utf-8") as f:
            f.write(out)
        return

    print("读进程内存需要管理员权限（只读）")
    print("请在 UAC 窗口点「是」")
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable,
        f'-X utf8 "{os.path.abspath(__file__)}"', HERE, 0)
    print("✓ 已提交" if rc > 32 else f"✗ 失败 {rc}")


if __name__ == "__main__":
    main()
