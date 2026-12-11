# -*- coding: utf-8 -*-
"""
抓包代理开关 —— 用 PAC 只把 e听说 流量导给 mitmproxy，不动 VPN。

用法：
    python capture_ctl.py on      开启（PAC 分流）
    python capture_ctl.py off     恢复原代理
    python capture_ctl.py status  看当前状态

原理：
    系统代理开着 127.0.0.1:12000（你的 VPN）。
    PAC 脚本让 ets100.com 走 8888（mitmproxy），其余仍走 12000。
    VPN 连接不受影响。
"""
import json
import os
import subprocess
import sys
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
BACKUP = os.path.join(HERE, "data", "backup", "proxy_settings.json")
PAC = os.path.join(HERE, "data", "capture", "fe_capture.pac")
REG = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


def _get(name, default=None):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as k:
            return winreg.QueryValueEx(k, name)[0]
    except (FileNotFoundError, OSError):
        return default


def _set(name, value, kind=winreg.REG_SZ):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG, 0,
                        winreg.KEY_SET_VALUE) as k:
        if value is None:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(k, name, 0, kind, value)


def _refresh():
    """通知系统代理设置已变（否则要等下次网络请求）"""
    try:
        import ctypes
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(None, 39, None, 0)   # INTERNET_OPTION_SETTINGS_CHANGED
        wininet.InternetSetOptionW(None, 37, None, 0)   # INTERNET_OPTION_REFRESH
    except Exception:
        pass


def on() -> None:
    if not os.path.exists(PAC):
        print(f"✗ PAC 文件不存在: {PAC}")
        return

    # 备份（只在没有备份时）
    if not os.path.exists(BACKUP):
        os.makedirs(os.path.dirname(BACKUP), exist_ok=True)
        b = {
            "ProxyEnable": _get("ProxyEnable"),
            "ProxyServer": _get("ProxyServer"),
            "ProxyOverride": _get("ProxyOverride"),
            "AutoConfigURL": _get("AutoConfigURL"),
            "savedAt": __import__("datetime").datetime.now().isoformat(timespec="s"),
        }
        with open(BACKUP, "w", encoding="utf-8") as f:
            json.dump(b, f, ensure_ascii=False, indent=2)
        print("已备份原代理设置 →", BACKUP)

    pac_url = "file:///" + PAC.replace("\\", "/")
    _set("AutoConfigURL", pac_url)
    _refresh()

    print()
    print("✓ PAC 已启用")
    print(f"  PAC 地址 : {pac_url}")
    print(f"  e听说    → mitmproxy 127.0.0.1:8888")
    print(f"  其余流量 → 原 VPN 127.0.0.1:12000（不受影响）")
    print()
    print("下一步：在 E听说 里点一次「刷新列表」或进入作业页")
    print("        然后运行 python capture_ctl.py status 看抓到什么")


def off() -> None:
    if not os.path.exists(BACKUP):
        _set("AutoConfigURL", None)
        _refresh()
        print("✓ PAC 已清除（无备份可恢复）")
        return

    with open(BACKUP, "r", encoding="utf-8-sig") as f:
        b = json.load(f)

    _set("AutoConfigURL", b.get("AutoConfigURL"))
    if b.get("ProxyServer") is not None:
        _set("ProxyServer", b["ProxyServer"])
    if b.get("ProxyEnable") is not None:
        _set("ProxyEnable", int(b["ProxyEnable"]), winreg.REG_DWORD)
    if b.get("ProxyOverride") is not None:
        _set("ProxyOverride", b["ProxyOverride"])
    _refresh()

    print("✓ 已恢复原代理设置")
    print(f"  ProxyServer : {b.get('ProxyServer')}")
    print(f"  ProxyEnable : {b.get('ProxyEnable')}")
    print(f"  AutoConfigURL: {b.get('AutoConfigURL') or '(无)'}")


def status() -> None:
    print("系统代理:")
    for name in ("ProxyEnable", "ProxyServer", "AutoConfigURL"):
        v = _get(name)
        print(f"  {name:16s} {v!r}")

    print()
    print("抓包文件:")
    cap = os.path.join(HERE, "data", "capture")
    for name in ("flows.jsonl", "sync_v2.jsonl", "zips.txt"):
        p = os.path.join(cap, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                n = sum(1 for _ in f)
            size = os.path.getsize(p)
            print(f"  {name:16s} {n} 行 / {size} 字节")
        else:
            print(f"  {name:16s} 不存在")

    raw = os.path.join(cap, "raw")
    n_raw = len(os.listdir(raw)) if os.path.isdir(raw) else 0
    print(f"  {'raw/':16s} {n_raw} 个文件")

    print()
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='mitmdump.exe'\" "
         "| Select-Object -ExpandProperty ProcessId"],
        capture_output=True, text=True, timeout=20)
    pid = (r.stdout or "").strip()
    print(f"mitmdump: {'运行中 PID ' + pid if pid else '✗ 未运行'}")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "on":
        on()
    elif cmd == "off":
        off()
    else:
        status()


if __name__ == "__main__":
    main()
