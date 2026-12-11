# -*- coding: utf-8 -*-
"""
DNS 劫持 + 本地 443 拦截 —— 让 E听说 直连流量进 mitmproxy。

需要管理员权限（改 hosts + 监听 443）。
由 elevated_setup.py 以管理员身份调用。

步骤：
  1. 备份 hosts
  2. 加 127.0.0.1 api.ets100.com 等条目
  3. 刷新 DNS 缓存
  4. 启动 mitmproxy 监听 443（透明模式，证书已装）
"""
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOSTS = r"C:\Windows\System32\drivers\etc\hosts"
BACKUP = os.path.join(HERE, "data", "backup", "hosts.bak")
MARK = "# >>> Fe Local capture >>>"
MARK_END = "# <<< Fe Local capture <<<"

DOMAINS = [
    "api.ets100.com",
    "cdn.subject.ets100.com",
    "www.ets100.com",
    "pass.changyan.com",
]


def backup():
    os.makedirs(os.path.dirname(BACKUP), exist_ok=True)
    if not os.path.exists(BACKUP):
        shutil.copy2(HOSTS, BACKUP)
        print(f"  已备份 hosts → {BACKUP}")
    else:
        print(f"  备份已存在 {BACKUP}")


def add():
    with open(HOSTS, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    if MARK in content:
        print("  hosts 条目已存在，跳过")
        return
    block = ["", MARK]
    for d in DOMAINS:
        block.append(f"127.0.0.1 {d}")
    block.append(MARK_END)
    with open(HOSTS, "a", encoding="utf-8") as f:
        f.write("\n".join(block) + "\n")
    print("  已写入 hosts:")
    for d in DOMAINS:
        print(f"    127.0.0.1 {d}")


def remove():
    if not os.path.exists(HOSTS):
        return
    with open(HOSTS, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    out, skip = [], False
    for ln in lines:
        if MARK in ln:
            skip = True
            continue
        if MARK_END in ln:
            skip = False
            continue
        if not skip:
            out.append(ln)
    with open(HOSTS, "w", encoding="utf-8") as f:
        f.writelines(out)
    print("  已移除 hosts 条目")


def flush_dns():
    subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=30)
    print("  DNS 缓存已刷新")


def start_mitm():
    exe = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                       "Programs", "Python", "Python310", "Scripts", "mitmdump.exe")
    if not os.path.exists(exe):
        print(f"  ✗ mitmdump 不存在: {exe}")
        return None
    # 先杀掉旧的
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='mitmdump.exe'\" "
                    "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                   capture_output=True, timeout=20)
    time.sleep(1)
    # 清空旧抓包
    cap = os.path.join(HERE, "data", "capture")
    for n in ("flows.jsonl", "sync_v2.jsonl", "zips.txt"):
        p = os.path.join(cap, n)
        if os.path.exists(p):
            os.remove(p)
    raw = os.path.join(cap, "raw")
    if os.path.isdir(raw):
        for f in os.listdir(raw):
            os.remove(os.path.join(raw, f))

    # 监听 443，transparent 模式处理直连
    proc = subprocess.Popen(
        [exe, "-p", "443", "--mode", "transparent",
         "-s", os.path.join(HERE, "capture_ets.py"),
         "--set", "termlog_verbosity=warn"],
        cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(5)
    if proc.poll() is None:
        print(f"  ✓ mitmproxy 监听 443，PID {proc.pid}")
        return proc
    print("  ✗ mitmproxy 启动失败")
    return None


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "on"
    if cmd == "on":
        print("== 开启 DNS 劫持 ==")
        backup()
        add()
        flush_dns()
        start_mitm()
        print()
        print("完成。现在在 E听说 里点「刷新列表」，然后检查抓包。")
    elif cmd == "off":
        print("== 关闭 DNS 劫持 ==")
        remove()
        flush_dns()
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process -Filter \"Name='mitmdump.exe'\" "
                        "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                       capture_output=True, timeout=20)
        print("  mitmproxy 已停止")
        print()
        print("完成。hosts 已恢复原状。")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
