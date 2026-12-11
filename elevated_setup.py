# -*- coding: utf-8 -*-
"""
以管理员身份运行 dns_hijack.py（通过 UAC 弹窗）。

用法：
    python elevated_setup.py on     申请提权并开启劫持
    python elevated_setup.py off    申请提权并关闭
"""
import ctypes
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "dns_hijack.py")


def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() == 1
    except Exception:
        return False


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "on"

    if is_admin():
        # 已经是管理员，直接执行
        import subprocess
        r = subprocess.run([sys.executable, "-X", "utf8", SCRIPT, cmd],
                           capture_output=True, text=True, timeout=120)
        print(r.stdout or "")
        if r.stderr:
            print(r.stderr[:600])
        return

    print(f"需要管理员权限，正在弹出 UAC 授权窗口…")
    print("请在弹出的窗口里点「是」")
    print()

    # ShellExecuteW 的 runas 动词会触发 UAC
    params = f'-X utf8 "{SCRIPT}" {cmd}'
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, params, HERE, 1)
    if rc > 32:
        print("✓ 已提交提权请求")
        print("  授权后会有一个新窗口显示执行结果")
    else:
        print(f"✗ 提权失败 (code {rc})")
        print("  请手动：右键 PowerShell → 以管理员身份运行")
        print(f"  然后执行: python -X utf8 \"{SCRIPT}\" {cmd}")


if __name__ == "__main__":
    main()
