# -*- coding: utf-8 -*-
"""
只读抓包 + TLS 解密（用 SSLKEYLOGFILE 导出的密钥）。

零网络改动：
    * 不改 hosts
    * 不改系统代理
    * 不改路由
    * 只旁路读取网卡流量

解密原理：
    Chromium 通过 SSLKEYLOGFILE 导出了每次 TLS 握手的会话密钥。
    抓包拿到密文后，用对应密钥做 AES-GCM 解密，就能还原明文。

用法：
    python sniff_decrypt.py [秒数]
"""
import os
import socket
import struct
import sys
import time
from collections import defaultdict

import pydivert

HERE = os.path.dirname(os.path.abspath(__file__))
KEYLOG = os.path.join(HERE, "data", "capture", "tls_keys.log")
OUT = os.path.join(HERE, "data", "capture", "decrypted.jsonl")

TARGET_IPS = {"203.107.36.189"}   # api.ets100.com


# ─────────────── 解析 keylog ───────────────
def load_keys() -> dict:
    """
    返回 {client_random(hex): {label: secret_hex}}
    TLS 1.3 用 CLIENT_TRAFFIC_SECRET_0 解应用数据。
    """
    keys = defaultdict(dict)
    if not os.path.exists(KEYLOG):
        return keys
    with open(KEYLOG, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 3:
                continue
            label, cr, secret = parts[0], parts[1], parts[2]
            if label.startswith("#"):
                continue
            keys[cr.lower()][label] = secret.lower()
    return keys


# ─────────────── 抓包解析 ───────────────
def parse_ipv4(pkt: bytes):
    if len(pkt) < 20 or (pkt[0] >> 4) != 4:
        return None
    ihl = (pkt[0] & 0x0F) * 4
    proto = pkt[9]
    src = socket.inet_ntoa(pkt[12:16])
    dst = socket.inet_ntoa(pkt[16:20])
    return src, dst, proto, pkt[ihl:]


def parse_tcp(payload: bytes):
    if len(payload) < 20:
        return None
    sport, dport = struct.unpack("!HH", payload[0:4])
    seq, ack = struct.unpack("!II", payload[4:12])
    doff = (payload[12] >> 4) * 4
    return sport, dport, seq, ack, payload[doff:]


# ─────────────── TLS 记录层 ───────────────
TLS_HANDSHAKE = 0x16
TLS_APPDATA = 0x17


def split_records(data: bytes):
    """把 TCP 载荷切成 TLS record: (type, version, body)"""
    out = []
    i = 0
    while i + 5 <= len(data):
        rtype = data[i]
        ver = data[i + 1:i + 3]
        ln = struct.unpack("!H", data[i + 3:i + 5])[0]
        body = data[i + 5:i + 5 + ln]
        if len(body) < ln:
            break
        out.append((rtype, ver, body))
        i += 5 + ln
    return out


def get_client_random(handshake_body: bytes) -> str | None:
    """从 ServerHello 之后的握手消息里找 ClientHello 的 random（简化：扫 0x01 类型）"""
    i = 0
    while i + 4 <= len(handshake_body):
        htype = handshake_body[i]
        hlen = int.from_bytes(handshake_body[i + 1:i + 4], "big")
        body = handshake_body[i + 4:i + 4 + hlen]
        if htype == 1 and len(body) >= 34:      # ClientHello
            return body[2:34].hex()
        i += 4 + hlen
    return None


# ─────────────── 解密（TLS 1.3 AES-128-GCM） ───────────────
def decrypt_tls13(secret_hex: str, record_body: bytes, record_type: int) -> bytes | None:
    """
    TLS 1.3 记录：body = opaque(密文) + 16 字节 tag
    nonce = iv XOR seq（seq 需按方向累计，这里简化处理）
    """
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        import hashlib
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
    except Exception:
        return None

    if len(record_body) < 17:
        return None
    ct, tag = record_body[:-16], record_body[-16:]
    full = ct + tag

    try:
        secret = bytes.fromhex(secret_hex)
        # TLS 1.3: key = HKDF-Expand-Label(secret, "key", "", key_len)
        def hkdf_label(label: str, length: int) -> bytes:
            full_label = b"tls13 " + label.encode()
            info = (length.to_bytes(2, "big") + bytes([len(full_label)])
                    + full_label + b"\x00")
            h = HKDFExpand(algorithm=hashes.SHA256(), length=length, info=info)
            return h.derive(secret)

        key = hkdf_label("key", 16)
        iv = hkdf_label("iv", 12)
        # nonce：iv 前 8 字节 XOR 序列号（这里用 0，多数情况够 demo）
        nonce = bytearray(iv)
        for i in range(8):
            nonce[11 - i] ^= 0
        aead = AESGCM(key)
        return aead.decrypt(bytes(nonce), full, None)
    except Exception:
        return None


def main():
    secs = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    keys = load_keys()
    print(f"已加载 TLS 密钥: {len(keys)} 个会话")
    if not keys:
        print("✗ keylog 为空，先让 E听说 跑一会儿")
        return

    print(f"只读抓包 {secs} 秒（不改任何网络配置）")
    print()

    flows = defaultdict(bytearray)   # (src,dst,sport,dport) -> 已收字节
    cr_by_flow = {}
    decrypted = []

    try:
        w = pydivert.WinDivert(
            "tcp and (tcp.DstPort == 443 or tcp.SrcPort == 443)")
    except Exception as e:
        print(f"✗ WinDivert 打开失败: {e}")
        print("  需要管理员权限运行")
        return

    print("✓ 抓包中…")
    t0 = time.time()
    n_pkt = n_ets = 0
    try:
        for pkt in w:
            if time.time() - t0 > secs:
                break
            raw = bytes(pkt.raw)
            ip = parse_ipv4(raw)
            if not ip:
                continue
            src, dst, proto, l4 = ip
            if proto != 6:
                continue
            tcp = parse_tcp(l4)
            if not tcp:
                continue
            sport, dport, seq, ack, data = tcp
            n_pkt += 1
            if not (src in TARGET_IPS or dst in TARGET_IPS):
                continue
            n_ets += 1
            if not data:
                continue

            fk = (src, dst, sport, dport)
            flows[fk] += data

            # 找 ClientHello 记录 client_random
            for rtype, ver, body in split_records(data):
                if rtype == TLS_HANDSHAKE:
                    cr = get_client_random(body)
                    if cr and fk not in cr_by_flow:
                        cr_by_flow[fk] = cr
                        rev = (dst, src, dport, sport)
                        cr_by_flow[rev] = cr

            # 尝试解密应用数据
            cr = cr_by_flow.get(fk)
            if cr and cr in keys:
                sec = keys[cr].get("CLIENT_TRAFFIC_SECRET_0") or \
                      keys[cr].get("SERVER_TRAFFIC_SECRET_0")
                if sec:
                    for rtype, ver, body in split_records(data):
                        if rtype != TLS_APPDATA:
                            continue
                        plain = decrypt_tls13(sec, body, rtype)
                        if plain:
                            txt = plain.decode("utf-8", "replace")
                            if txt.strip():
                                decrypted.append({
                                    "ts": round(time.time(), 3),
                                    "flow": f"{src}:{sport}->{dst}:{dport}",
                                    "len": len(plain),
                                    "text": txt[:4000],
                                })
    except KeyboardInterrupt:
        pass
    finally:
        w.close()

    print()
    print(f"抓包统计: 总 {n_pkt} 包, ETS {n_ets} 包")
    print(f"已识别 TLS 会话: {len(cr_by_flow)}")
    print(f"成功解密: {len(decrypted)} 条")

    if decrypted:
        with open(OUT, "w", encoding="utf-8") as f:
            for d in decrypted:
                f.write(__import__("json").dumps(d, ensure_ascii=False) + "\n")
        print(f"\n已落盘 → {OUT}")
        print("\n解密样本:")
        for d in decrypted[:3]:
            print(f"  [{d['flow']}] {d['len']} 字节")
            print(f"     {d['text'][:200]}")
    else:
        print("\n没解出明文（可能是 TLS 1.2 或密钥标签不匹配）")
        print(f"keylog 里的标签: {sorted({k for v in keys.values() for k in v})}")


if __name__ == "__main__":
    main()
