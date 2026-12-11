# -*- coding: utf-8 -*-
"""
解析 pcapng + 用 SSLKEYLOGFILE 解密 TLS 1.3，还原 HTTP 明文。

纯标准库实现，不依赖 scapy / dpkt。

用法：
    python decrypt_pcap.py <pcapng> <keylog>
"""
import json
import os
import socket
import struct
import sys
from collections import defaultdict

# ─────────── keylog ───────────
def load_keys(path):
    """{client_random_hex: {label: secret_hex}}"""
    keys = defaultdict(dict)
    if not os.path.exists(path):
        return keys
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            p = line.split()
            if len(p) < 3 or p[0].startswith("#"):
                continue
            keys[p[1].lower()][p[0]] = p[2].lower()
    return keys


# ─────────── pcapng 解析 ───────────
def iter_packets(path):
    """从 pcapng 里迭代出 (linktype, 原始帧字节)"""
    with open(path, "rb") as f:
        data = f.read()

    i = 0
    endian = "<"
    linktype = 1
    n = len(data)

    while i + 12 <= n:
        btype = struct.unpack(endian + "I", data[i:i + 4])[0]
        if btype == 0x0A0D0D0A:            # SHB，看字节序
            bom = struct.unpack("<I", data[i + 8:i + 12])[0]
            endian = "<" if bom == 0x1A2B3C4D else ">"
            btype = struct.unpack(endian + "I", data[i:i + 4])[0]
        blen = struct.unpack(endian + "I", data[i + 4:i + 8])[0]
        if blen < 12 or i + blen > n:
            break
        body = data[i + 8:i + blen - 4]

        if btype == 0x00000001:            # IDB
            linktype = struct.unpack(endian + "H", body[0:2])[0]
        elif btype == 0x00000006:          # EPB
            if len(body) >= 20:
                caplen = struct.unpack(endian + "I", body[12:16])[0]
                pkt = body[20:20 + caplen]
                yield linktype, pkt
        i += blen


def parse_eth(pkt, linktype):
    """返回 IPv4 载荷或 None"""
    if linktype == 1:                      # Ethernet
        if len(pkt) < 14:
            return None
        et = struct.unpack("!H", pkt[12:14])[0]
        if et != 0x0800:
            return None
        return pkt[14:]
    if linktype == 101:                    # RAW
        return pkt
    if linktype == 113:                    # Linux SLL
        if len(pkt) < 16:
            return None
        if struct.unpack("!H", pkt[14:16])[0] != 0x0800:
            return None
        return pkt[16:]
    return None


def parse_ipv4(p):
    if len(p) < 20 or (p[0] >> 4) != 4:
        return None
    ihl = (p[0] & 0x0F) * 4
    proto = p[9]
    src = socket.inet_ntoa(p[12:16])
    dst = socket.inet_ntoa(p[16:20])
    return src, dst, proto, p[ihl:]


def parse_tcp(l4):
    if len(l4) < 20:
        return None
    sport, dport = struct.unpack("!HH", l4[0:4])
    doff = (l4[12] >> 4) * 4
    return sport, dport, l4[doff:]


# ─────────── TLS ───────────
def tls_records(data):
    out, i = [], 0
    while i + 5 <= len(data):
        rt = data[i]
        ln = struct.unpack("!H", data[i + 3:i + 5])[0]
        body = data[i + 5:i + 5 + ln]
        if len(body) < ln:
            break
        out.append((rt, body))
        i += 5 + ln
    return out


def client_random_from_handshake(body):
    """在握手消息流里找 ClientHello(1) 的 random"""
    i = 0
    while i + 4 <= len(body):
        ht = body[i]
        hl = int.from_bytes(body[i + 1:i + 4], "big")
        hb = body[i + 4:i + 4 + hl]
        if ht == 1 and len(hb) >= 34:
            return hb[2:34].hex()
        i += 4 + hl
    return None


def hkdf_expand_label(secret, label, length, hashmod=32):
    """TLS 1.3 HKDF-Expand-Label"""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
    full = b"tls13 " + label.encode()
    info = length.to_bytes(2, "big") + bytes([len(full)]) + full + b"\x00"
    return HKDFExpand(algorithm=hashes.SHA256(), length=length, info=info).derive(secret)


def make_aead(secret_hex, direction):
    """返回 (AESGCM, iv) 或 None"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception:
        return None
    try:
        secret = bytes.fromhex(secret_hex)
        # 按密钥长度选算法
        keylen = len(secret) * 8
        if keylen >= 48:      # SHA384
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
            def exp(label, ln):
                full = b"tls13 " + label.encode()
                info = ln.to_bytes(2, "big") + bytes([len(full)]) + full + b"\x00"
                return HKDFExpand(algorithm=hashes.SHA384(), length=ln,
                                  info=info).derive(secret)
            key, iv = exp("key", 32), exp("iv", 12)
        else:
            key = hkdf_expand_label(secret, "key", 16)
            iv = hkdf_expand_label(secret, "iv", 12)
        return AESGCM(key), iv
    except Exception:
        return None


def decrypt_records(records, secret_hex, seq_start=0):
    """解密一串 Application Data 记录，返回明文 bytes 列表"""
    aead_iv = make_aead(secret_hex, None)
    if not aead_iv:
        return []
    aead, iv = aead_iv
    out = []
    seq = seq_start
    for rt, body in records:
        if rt != 0x17 or len(body) < 17:
            continue
        # TLS 1.3: 最后 16 字节是 tag；前面可能含 padding
        ct = body
        nonce = bytearray(iv)
        for i in range(8):
            nonce[11 - i] ^= (seq >> (8 * i)) & 0xFF
        try:
            plain = aead.decrypt(bytes(nonce), ct, None)
            out.append(plain)
        except Exception:
            pass
        seq += 1
    return out


def tls12_key_block(master_secret_hex: str, client_random: bytes,
                    server_random: bytes, key_len: int = 16,
                    iv_len: int = 0, hashmod: str = "sha256"):
    """
    TLS 1.2 PRF → key block
    PRF(secret, label, seed) = P_hash(secret, label + seed)
    输出顺序: client_write_MAC, server_write_MAC,
              client_write_key, server_write_key,
              client_write_IV, server_write_IV
    """
    import hashlib
    import hmac

    secret = bytes.fromhex(master_secret_hex)
    label = b"key expansion"
    seed = server_random + client_random     # 注意顺序

    hfun = hashlib.sha256 if hashmod == "sha256" else hashlib.sha384

    def P_hash(secret, seed, n):
        out = b""
        a = seed
        while len(out) < n:
            a = hmac.new(secret, a, hfun).digest()
            out += hmac.new(secret, a + seed, hfun).digest()
        return out[:n]

    # 没有 MAC key 长度信息时，按常见套件处理
    mac_len = 0     # AEAD 套件（AES-GCM）MAC key 长度为 0
    total = mac_len * 2 + key_len * 2 + iv_len * 2
    block = P_hash(secret, label + seed, total)

    off = 0
    cw_mac = block[off:off + mac_len]; off += mac_len
    sw_mac = block[off:off + mac_len]; off += mac_len
    cw_key = block[off:off + key_len]; off += key_len
    sw_key = block[off:off + key_len]; off += key_len
    cw_iv = block[off:off + iv_len]; off += iv_len
    sw_iv = block[off:off + iv_len]
    return cw_key, sw_key, cw_iv, sw_iv


def get_server_random(records):
    """从握手记录里找 ServerHello(2) 的 random"""
    for rt, body in records:
        if rt != 0x16:
            continue
        i = 0
        while i + 4 <= len(body):
            ht = body[i]
            hl = int.from_bytes(body[i + 1:i + 4], "big")
            hb = body[i + 4:i + 4 + hl]
            if ht == 2 and len(hb) >= 34:
                return hb[2:34]
            i += 4 + hl
    return None


def get_cipher_suite(records):
    """从 ServerHello 里取 cipher suite 编号"""
    for rt, body in records:
        if rt != 0x16:
            continue
        i = 0
        while i + 4 <= len(body):
            ht = body[i]
            hl = int.from_bytes(body[i + 1:i + 4], "big")
            hb = body[i + 4:i + 4 + hl]
            if ht == 2 and len(hb) >= 35:
                # ServerHello: version(2) random(32) sid_len(1) sid
                sid_len = hb[34]
                off = 35 + sid_len
                if len(hb) >= off + 2:
                    return struct.unpack("!H", hb[off:off + 2])[0]
            i += 4 + hl
    return None


def decrypt_tls12_gcm(records, master_hex, client_random, server_random,
                      is_client_to_server):
    """
    解密 TLS 1.2 AES-GCM 应用数据。
    记录格式: explicit_nonce(8) + ciphertext + tag(16)
    nonce = salt(4) + explicit_nonce(8)
    AAD = seq(8) + type(1) + version(2) + length(2)
    """
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception:
        return []

    cw_key, sw_key, cw_iv, sw_iv = tls12_key_block(
        master_hex, client_random, server_random, key_len=16, iv_len=4)

    key = cw_key if is_client_to_server else sw_key
    salt = cw_iv if is_client_to_server else sw_iv
    aead = AESGCM(key)

    out = []
    seq = 0
    for rt, body in records:
        if rt != 0x17 or len(body) < 24:
            continue
        explicit = body[:8]
        ct = body[8:]
        nonce = salt + explicit
        aad = struct.pack("!Q", seq) + bytes([rt]) + b"\x03\x03" + \
              struct.pack("!H", len(body) - 8 - 16)
        try:
            plain = aead.decrypt(nonce, ct, aad)
            out.append(plain)
        except Exception:
            pass
        seq += 1
    return out


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return

    pcap, keylog = sys.argv[1], sys.argv[2]
    if not os.path.exists(pcap):
        print(f"✗ pcap 不存在: {pcap}")
        return

    keys = load_keys(keylog)
    print(f"TLS 密钥: {len(keys)} 个会话")

    streams = defaultdict(bytearray)
    cr_of = {}
    records_of = defaultdict(list)
    n_pkt = n_ets = 0

    for lt, frame in iter_packets(pcap):
        ip = parse_eth(frame, lt)
        if not ip:
            continue
        v4 = parse_ipv4(ip)
        if not v4:
            continue
        src, dst, proto, l4 = v4
        if proto != 6:
            continue
        tcp = parse_tcp(l4)
        if not tcp:
            continue
        sport, dport, data = tcp
        n_pkt += 1
        if not data:
            continue
        n_ets += 1

        fk = (src, dst, sport, dport)
        streams[fk] += data
        recs = tls_records(data)
        records_of[fk].extend(recs)
        for rt, body in recs:
            if rt == 0x16:
                cr = client_random_from_handshake(body)
                if cr and fk not in cr_of:
                    cr_of[fk] = cr
                    cr_of[(dst, src, dport, sport)] = cr

    print(f"抓包: {n_pkt} TCP 包, {n_ets} 有载荷, {len(streams)} 条流")
    print(f"识别 TLS 会话: {len(cr_of)}")

    results = []
    for fk, buf in streams.items():
        cr = cr_of.get(fk)
        if not cr:
            continue
        k = keys.get(cr.lower())
        if not k:
            continue

        recs = records_of[fk]
        master = k.get("CLIENT_RANDOM")          # TLS 1.2: master secret
        if not master:
            continue

        sr = get_server_random(recalls := recs)
        if not sr:
            continue
        cr_bytes = bytes.fromhex(cr)
        is_c2s = fk[0] != "203.107.36.189"

        for plain in decrypt_tls12_gcm(recs, master, cr_bytes, sr, is_c2s):
            txt = plain.decode("utf-8", "replace")
            if txt.strip():
                results.append({"flow": f"{fk[0]}:{fk[2]}->{fk[1]}:{fk[3]}",
                                "len": len(plain), "text": txt[:8000]})

    print(f"\n解出明文: {len(results)} 条")
    out = os.path.join(os.path.dirname(pcap), "decrypted.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"已落盘 → {out}")

    for r in results[:6]:
        print(f"\n[{r['flow']}] {r['len']} 字节")
        print("  " + r["text"][:400].replace("\n", "\n  "))

    if not results:
        print("\n没解出。检查：")
        print(f"  keylog 标签: {sorted({x for v in keys.values() for x in v})[:6]}")
        print("  若是 CLIENT_RANDOM → TLS 1.2，应走 decrypt_tls12_gcm")


if __name__ == "__main__":
    main()
