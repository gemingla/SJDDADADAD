# -*- coding: utf-8 -*-
"""
提权：启动 WinDivert 服务 + 只读抓包解密。

输出直接打印到新窗口（不用 cmd 重定向，避免编码问题）。
全程不改 hosts / 代理 / 路由。
"""
import ctypes
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "sniff_decrypt.py")
LOG = os.path.join(HERE, "data", "capture", "sniff_result.txt")


def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() == 1
    except Exception:
        return False


def run_as_admin(secs: str) -> None:
    """提权运行本脚本自己，输出写文件"""
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable,
        f'-X utf8 "{os.path.abspath(__file__)}" {secs} --admin',
        HERE, 0)
    if rc > 32:
        print("✓ 已提交提权请求，请在 UAC 窗口点「是」")
    else:
        print(f"✗ 提权失败 code={rc}")


def admin_main(secs: str) -> None:
    lines = []

    def log(s=""):
        lines.append(str(s))

    log("== 已提权 ==")

    # 1) 启动 WinDivert 服务
    log("启动 WinDivert 驱动:")
    r = subprocess.run(["sc", "start", "WinDivert"],
                       capture_output=True, timeout=30)
    out = (r.stdout or b"").decode("gbk", "replace").strip()
    log("  " + (out or "无输出"))

    import time
    time.sleep(2)

    # 2) 抓包解密
    log("")
    log(f"抓包 {secs} 秒（只读，不改任何配置）:")
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", SCRIPT, secs],
                           capture_output=True, timeout=int(secs) + 120)
        log(r.stdout.decode("utf-8", "replace"))
        err = r.stderr.decode("utf-8", "replace")
        if err.strip():
            log("STDERR: " + err[:1500])
    except subprocess.TimeoutExpired:
        log("  抓包超时")

    with open(LOG, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("\n".join(lines))


def main():
    if "--admin" in sys.argv:
        secs = next((a for a in sys.argv[1:] if a.isdigit()), "40")
        admin_main(secs)
        return

    secs = sys.argv[1] if len(sys.argv) > 1 else "40"

    if is_admin():
        admin_main(secs)
        return

    print("需要管理员权限（启动 WinDivert 驱动 + 只读抓包）")
    print("全程不改 hosts / 代理 / 路由")
    print()
    run_as_admin(secs)


if __name__ == "__main__":
    main()
