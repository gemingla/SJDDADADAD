# -*- coding: utf-8 -*-
"""
解密 pcapng → 只看 ets100 相关流量 → 支持 TLS 1.2 + 1.3。

用法：
    python decrypt_http.py <pcapng> <keylog>
"""
import gzip
import json
import os
import struct
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from decrypt_pcap import (iter_packets, parse_eth, parse_ipv4, tls_records,
                          client_random_from_handshake, load_keys,
                          get_server_random, decrypt_tls12_gcm)

# ets100 的 IP（api / cdn）
ETS_IPS = {"203.107.36.189"}
ETS_HOST_HINT = ("ets100",)


def parse_tcp_full(l4):
    if len(l4) < 20:
        return None
    sp, dp = struct.unpack("!HH", l4[0:4])
    seq = struct.unpack("!I", l4[4:8])[0]
    doff = (l4[12] >> 4) * 4
    return sp, dp, seq, l4[doff:]


def dechunk(body):
    out, i = b"", 0
    while i < len(body):
        j = body.find(b"\r\n", i)
        if j < 0:
            break
        try:
            size = int(body[i:j].split(b";")[0].strip() or b"0", 16)
        except ValueError:
            break
        if size == 0:
            break
        s = j + 2
        out += body[s:s + size]
        i = s + size + 2
    return out


def split_http(buf):
    msgs, i = [], 0
    while i < len(buf):
        se = buf.find(b"\r\n\r\n", i)
        if se < 0:
            break
        head = buf[i:se].decode("utf-8", "replace")
        lines = head.split("\r\n")
        first = lines[0] if lines else ""
        rest = buf[se + 4:]
        clen, chunked, gz = None, False, False
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            kl, vs = k.strip().lower(), v.strip()
            if kl == "content-length":
                try:
                    clen = int(vs)
                except ValueError:
                    pass
            elif kl == "transfer-encoding" and "chunked" in vs.lower():
                chunked = True
            elif kl == "content-encoding" and "gzip" in vs.lower():
                gz = True
        if chunked:
            body, consumed = dechunk(rest), len(rest)
        elif clen is not None:
            body, consumed = rest[:clen], clen
        else:
            body, consumed = rest, len(rest)
        if gz and body:
            try:
                body = gzip.decompress(body)
            except Exception:
                pass
        if first or body:
            msgs.append((first, head, body))
        i = se + 4 + consumed
        if consumed <= 0:
            break
    return msgs


# ───────── TLS 1.3 ─────────
def tls13_decrypt(records, secret_hex, seq_start=0):
    """TLS 1.3: AES-GCM，nonce = iv XOR seq，无 explicit nonce"""
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
    except Exception:
        return []

    secret = bytes.fromhex(secret_hex)
    algo = hashes.SHA384() if len(secret) >= 48 else hashes.SHA256()

    def exp(label, ln):
        full = b"tls13 " + label.encode()
        info = ln.to_bytes(2, "big") + bytes([len(full)]) + full + b"\x00"
        return HKDFExpand(algorithm=algo, length=ln, info=info).derive(secret)

    key, iv = exp("key", 32 if len(secret) >= 48 else 16), exp("iv", 12)
    aead = AESGCM(key)

    out = []
    seq = seq_start
    for rt, body in records:
        if rt != 0x17 or len(body) < 17:
            continue
        nonce = bytearray(iv)
        for i in range(8):
            nonce[11 - i] ^= (seq >> (8 * i)) & 0xFF
        try:
            out.append(aead.decrypt(bytes(nonce), body, None))
        except Exception:
            pass
        seq += 1
    return out


def main():
    pcap, keylog = sys.argv[1], sys.argv[2]
    keys = load_keys(keylog)
    print(f"TLS 密钥: {len(keys)} 个会话")

    segs = defaultdict(list)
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
        # 只要 ets100 的流量
        if src not in ETS_IPS and dst not in ETS_IPS:
            continue
        t = parse_tcp_full(l4)
        if not t:
            continue
        sp, dp, seq, data = t
        if data:
            segs[(src, dst, sp, dp)].append((seq, data))

    print(f"ets100 TCP 流: {len(segs)}")

    all_recs = {}
    for fk, sg in segs.items():
        all_recs[fk] = tls_records(b"".join(d for _, d in sg))

    results = []
    stat = defaultdict(int)
    for fk, recs in all_recs.items():
        src, dst, sp, dp = fk
        if src in ETS_IPS:          # 只解客户端发出去的请求
            continue
        if not recs:
            stat["无记录"] += 1
            continue

        cr = next((client_random_from_handshake(b)
                   for rt, b in recs if rt == 0x16), None)
        if not cr:
            stat["无 ClientHello"] += 1
            continue
        k = keys.get(cr.lower())
        if not k:
            stat["keylog 无 cr"] += 1
            continue

        rev = (dst, src, dp, sp)
        rev_recs = all_recs.get(rev) or []
        sr = get_server_random(rev_recs) or get_server_random(recs)

        plains = []
        if "CLIENT_RANDOM" in k and sr:
            plains = decrypt_tls12_gcm(recs, k["CLIENT_RANDOM"],
                                       bytes.fromhex(cr), sr, True)
            if plains:
                stat["TLS1.2 解出"] += 1
        if not plains and "CLIENT_TRAFFIC_SECRET_0" in k:
            plains = tls13_decrypt(recs, k["CLIENT_TRAFFIC_SECRET_0"])
            if plains:
                stat["TLS1.3 解出"] += 1
        if not plains:
            stat["解密失败"] += 1
            continue

        raw = b"".join(plains)
        for first, head, body in split_http(raw):
            results.append({
                "flow": f"{src}:{sp}->{dst}:{dp}",
                "first": first,
                "head": head[:600],
                "bodyLen": len(body),
                "body": body.decode("utf-8", "replace")[:40000],
            })

    print("解密统计:")
    for k_, v in stat.items():
        print(f"   {k_:16s} {v}")
    print(f"\n还原 HTTP 请求: {len(results)} 条")

    out = os.path.join(os.path.dirname(pcap), "http_decrypted.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"已落盘 → {out}")

    print("\n请求列表:")
    for r in results[:40]:
        print("  ", r["first"][:120])

    hit = [r for r in results if "entity_id" in r["body"]]
    print(f"\n★ 含 entity_id: {len(hit)} 条")
    for r in hit[:8]:
        print("\n" + "=" * 62)
        print(f"{r['first']}")
        print("  " + r["body"][:900].replace("\n", "\n  "))

    hw = [r for r in results if "homework" in r["first"].lower()
          or "homework" in r["body"]]
    print(f"\n作业相关: {len(hw)} 条")
    for r in hw[:12]:
        print("  ", r["first"][:110])


if __name__ == "__main__":
    main()
