# -*- coding: utf-8 -*-
"""提权运行 mem_answer.py"""
import ctypes
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "mem_answer.py")
LOG = os.path.join(HERE, "data", "capture", "mem_answer.txt")


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() == 1
    except Exception:
        return False


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else "909815"

    if is_admin():
        r = subprocess.run([sys.executable, "-X", "utf8", SCRIPT, target],
                           capture_output=True, timeout=600)
        out = r.stdout.decode("utf-8", "replace")
        with open(LOG, "w", encoding="utf-8") as f:
            f.write(out)
        print(out[:6000])
        return

    print("读进程内存需要管理员权限（只读，不改配置）")
    print("请在 UAC 窗口点「是」")
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable,
        f'-X utf8 "{os.path.abspath(__file__)}" {target}',
        HERE, 0)
    print("✓ 已提交" if rc > 32 else f"✗ 失败 {rc}")


if __name__ == "__main__":
    main()
