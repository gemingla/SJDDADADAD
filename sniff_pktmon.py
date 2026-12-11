# -*- coding: utf-8 -*-
"""
pktmon 抓包 —— 需要抓到完整的 TLS 握手才能解密。

关键：TLS 密钥按 client_random 索引，必须抓到 ClientHello。
     已建立的连接抓不到握手，所以要：
       1. 抓包启动
       2. 断开旧连接（重启 E听说）
       3. E听说 重新握手 → 抓到 ClientHello
       4. 用 keylog 里对应密钥解密

用法：
    python sniff_pktmon.py 60
"""
import ctypes
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CAP = os.path.join(HERE, "data", "capture")
ETL = os.path.join(CAP, "ets.etl")
PCAP = os.path.join(CAP, "ets.pcapng")
KEYLOG = os.path.join(CAP, "tls_keys.log")
RESULT = os.path.join(CAP, "pktmon_result.txt")
TARGET_IP = "203.107.36.189"


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() == 1
    except Exception:
        return False


def sh(cmd, timeout=180):
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    return ((r.stdout or b"").decode("gbk", "replace"),
            (r.stderr or b"").decode("gbk", "replace"))


def admin_run(secs):
    lines = []

    def log(s=""):
        lines.append(str(s))

    log("== pktmon 抓包 ==")
    sh(["pktmon", "filter", "remove"])
    # 不限 IP，抓所有 443。限 IP 会漏掉走代理的流量。
    o, e = sh(["pktmon", "filter", "add", "ETS", "-t", "TCP", "-p", "443"])
    log("filter: " + (o or e).strip()[:150])

    # 全量抓（不设 pkt-size 限制），确保握手完整
    o, e = sh(["pktmon", "start", "--capture", "--pkt-size", "0",
               "--file-name", ETL])
    log("start: " + (o or e).strip()[:150])

    log("")
    log(f"抓包 {secs} 秒")
    log("★ 关键：请在这期间【重启 E听说】或【让它重新登录】")
    log("  因为 TLS 密钥按 client_random 索引，必须抓到握手包")
    time.sleep(secs)

    o, e = sh(["pktmon", "stop"])
    log("stop: " + (o or e).strip()[:150])

    if os.path.exists(ETL):
        o, e = sh(["pktmon", "etl2pcap", ETL, "--out", PCAP], timeout=240)
        log("etl2pcap: " + (o or e).strip()[:150])
    sh(["pktmon", "filter", "remove"])

    log("")
    log("== 解密 ==")
    if os.path.exists(PCAP):
        r = subprocess.run([sys.executable, "-X", "utf8",
                            os.path.join(HERE, "decrypt_pcap.py"), PCAP, KEYLOG],
                           capture_output=True, timeout=300)
        log(r.stdout.decode("utf-8", "replace"))
        err = r.stderr.decode("utf-8", "replace")
        if err.strip():
            log("ERR: " + err[:800])

    with open(RESULT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    secs = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 60

    if "--admin" in sys.argv or is_admin():
        admin_run(secs)
        return

    print("需要管理员权限（只读抓包，不改任何配置）")
    print("请在 UAC 窗口点「是」")
    print()
    print("★ 抓包期间请【重启 E听说】，这样才能抓到 TLS 握手包")
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable,
        f'-X utf8 "{os.path.abspath(__file__)}" {secs} --admin',
        HERE, 0)
    print("✓ 已提交" if rc > 32 else f"✗ 失败 {rc}")


if __name__ == "__main__":
    main()
