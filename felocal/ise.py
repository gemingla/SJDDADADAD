# -*- coding: utf-8 -*-
"""
ISE 语音评测客户端 —— 完整协议实现。

协议来源（逆向自 index-438fb852.js）：
    WebSocket: wss://oe-pub.eduaiplat.com/ws/v2/ise

    IseRequestStreaming（protobuf）:
        1  Base   base          deviceId/version/requestId/accessToken/businessId
        2  string language      "en"
        3  bytes  paper         UTF-8 原文
        4  bool   encrypt       true（仅标记，无实际加密）
        5  bytes  audioData     Speex 编码音频（首帧为空）
        6  uint32 sampleRate    16000
        7  string format        "speex"
        8  bool   endFlag       false / 末帧 true
        9  bool   isPsc         false
        10 int    topicType     0=音节 1=词 2=章
        11 string engineParam   JSON
        12 string content       原文
        13 int32  aioeFlag      2

    IseResponseStreaming:
        1  string code          "000000" = 成功
        2  string message       "请求成功"
        3  string sid
        4  Data   data:
             1 string mode     "result"
             2 string xml      评分 XML
             4 bool   endFlag
             7 string ...

重要：所谓 "encrypt" 只是 protobuf 紧凑编码，不是加密。
"""
from __future__ import annotations

import json
import re
import socket
import ssl
import struct
import time
import uuid

try:
    from . import cdp
except ImportError:
    import cdp

WS_HOST = "oe-pub.eduaiplat.com"
WS_PATH = "/ws/v2/ise"
WS_URL = f"wss://{WS_HOST}{WS_PATH}"

# ─── 从 E听说 真实首帧提取的参数（2026-12-04 抓包）───
# Base.appId 是 aid 字符串，不是 window.sdkAppId
APP_ID = "ksyyyxx-etszx"
UID = "111836054"
DEVICE_ID = "9C-C7-D3-5A-74-32"
VERSION = "ets-gpu"
DF = "SDK_oyUQvpiw"
EXT = "plat_ver\x125.7.9"      # map<string,string>: plat_ver = 5.7.9


# ══════════════════ protobuf 手写编解码 ══════════════════
def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _tag(field: int, wire: int) -> bytes:
    return _varint((field << 3) | wire)


def pb_bytes(field: int, data: bytes) -> bytes:
    if not data:
        return b""
    return _tag(field, 2) + _varint(len(data)) + data


def pb_str(field: int, s: str) -> bytes:
    return pb_bytes(field, s.encode("utf-8"))


def pb_bool(field: int, v: bool) -> bytes:
    return _tag(field, 0) + _varint(1 if v else 0)


def pb_int(field: int, v: int) -> bytes:
    return _tag(field, 0) + _varint(v)


def _read_varint(buf: bytes, pos: int):
    val, shift = 0, 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
    return None, pos


def pb_decode(buf: bytes) -> dict:
    """解 protobuf 为 {field_no: value}"""
    out = {}
    pos, n = 0, len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        if tag is None:
            break
        fno, wt = tag >> 3, tag & 7
        if wt == 0:
            v, pos = _read_varint(buf, pos)
            out[fno] = v
        elif wt == 2:
            ln, pos = _read_varint(buf, pos)
            if ln is None or pos + ln > n:
                break
            out[fno] = buf[pos:pos + ln]
            pos += ln
        elif wt == 5:
            out[fno] = buf[pos:pos + 4]
            pos += 4
        elif wt == 1:
            out[fno] = buf[pos:pos + 8]
            pos += 8
        else:
            break
    return out


# ══════════════════ 极简 WebSocket 客户端 ══════════════════
class WSClient:
    def __init__(self, url: str, token: str, timeout: float = 30):
        m = re.match(r"wss://([^/:]+)(:\d+)?(/.*)?", url)
        host = m.group(1)
        port = int(m.group(2)[1:]) if m.group(2) else 443
        path = m.group(3) or "/"

        raw = socket.create_connection((host, port), timeout=timeout)
        ctx = ssl.create_default_context()
        self.sock = ctx.wrap_socket(raw, server_hostname=host)
        self.sock.settimeout(timeout)

        key = "dGhlIHNhbXBsZSBub25jZQ=="
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"Origin: https://statics.ets100.com\r\n"
            f"Authorization: Bearer {token}\r\n"
            "\r\n"
        )
        self.sock.sendall(req.encode())

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake failed")
            buf += chunk
        head = buf.split(b"\r\n\r\n")[0].decode("latin1")
        if "101" not in head.split("\r\n")[0]:
            raise ConnectionError(f"upgrade failed: {head[:300]}")
        self._buf = buf.split(b"\r\n\r\n", 1)[1]

    def send_bin(self, payload: bytes) -> None:
        import os as _os
        mask = _os.urandom(4)
        n = len(payload)
        header = bytes([0x82])          # FIN + binary
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + n.to_bytes(2, "big")
        else:
            header += bytes([0x80 | 127]) + n.to_bytes(8, "big")
        masked = bytes(payload[i] ^ mask[i % 4] for i in range(n))
        self.sock.sendall(header + mask + masked)

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def recv(self):
        """返回 (opcode, payload)"""
        h = self._recv_exact(2)
        opcode = h[0] & 0x0F
        masked = bool(h[1] & 0x80)
        ln = h[1] & 0x7F
        if ln == 126:
            ln = int.from_bytes(self._recv_exact(2), "big")
        elif ln == 127:
            ln = int.from_bytes(self._recv_exact(8), "big")
        mask = self._recv_exact(4) if masked else b""
        data = self._recv_exact(ln)
        if masked:
            data = bytes(data[i] ^ mask[i % 4] for i in range(len(data)))
        return opcode, data

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


# ══════════════════ 请求构造 ══════════════════
# 参数统一在文件顶部定义（APP_ID / UID / DEVICE_ID / VERSION / DF）


# 注意：帧不补零。实测补零到 8192 会让服务端报
# "cannot parse invalid wire-format data"（零字节被当成非法 tag 0）。
# 真实捕获里的 8192 是 buffer 残留，有效 protobuf 只有前面一部分。
def _pad(payload: bytes) -> bytes:
    return payload          # 不填充


def build_base(access_token: str, device_id: str = "",
               business_id: str = "", app_id: str = "",
               uid: str = "") -> bytes:
    """
    Base 子消息 —— 字段编号严格对照 JS 里的 protobuf 定义，
    值取自 E听说 真实首帧：

        Base {
            1  string appId        "ksyyyxx-etszx"
            2  string uid          "111836054"
            3  string deviceId     "9C-C7-D3-5A-74-32"
            4  string version      "ets-gpu"
            5  string df           "SDK_oyUQvpiw"
            6  string requestId    32 位 hex
            7  string accessToken  JWT
            8  string businessId   可空
            9  map    ext          plat_ver=5.7.9
        }
    """
    rid = uuid.uuid4().hex
    parts = b""
    parts += pb_str(1, app_id or APP_ID)
    parts += pb_str(2, uid or UID)
    parts += pb_str(3, device_id or DEVICE_ID)
    parts += pb_str(4, VERSION)
    parts += pb_str(5, DF)
    parts += pb_str(6, rid)
    parts += pb_str(7, access_token)
    if business_id:
        parts += pb_str(8, business_id)
    # ext: map<string,string> { plat_ver: 5.7.9 }
    # 真实字节：0a08 "plat_ver" 1205 "5.7.9"（就是 entry 本身）
    entry = pb_str(1, "plat_ver") + pb_str(2, "5.7.9")
    parts += pb_bytes(9, entry)
    return parts

def build_engine_param(extra: dict | None = None) -> bytes:
    """
    engineParam 是 map<string,string>（id=11）。

    真实首帧的二进制：
        0a0d 726573756c7453746f72616765 12 04 74727565
        └┬─┘ └────────┬───────────────┘ └┬┘ └──┬──┘
        tag1  len13   "resultStorage"    tag2  len4 "true"

    注意：这里直接返回 **entry 内容**（key/value 两个字段），
    调用方用 pb_bytes(11, ...) 包一层即可，不要在这里再加 tag。

    之前多加了一层 0a15 前缀导致服务端解析失败。
    """
    kv = {"resultStorage": "true"}
    if extra:
        kv.update(extra)
    out = b""
    for k, v in kv.items():
        out += pb_str(1, str(k)) + pb_str(2, str(v))
    return out


def build_audio_frame(audio: bytes, end: bool = False) -> bytes:
    """
    音频帧 —— 只有 audioData(5) + endFlag(8)，不带任何参数。

    对照 JS：
        function encodeAudioFrame(e, t) {
            return ExamPreparationIseRequest.create({
                audioData: e, endFlag: t
            }).encode().finish();
        }

    之前每帧都塞完整参数，服务端会直接断连。
    """
    parts = b""
    if audio:
        parts += pb_bytes(5, audio)
    if end:
        parts += pb_bool(8, True)
    return parts


def build_request(access_token: str, text: str, audio: bytes,
                  end: bool = False, sample_rate: int = 16000,
                  category: str = "",
                  paper_id: str = "",
                  device_id: str = "",
                  fmt: str = "speex",
                  topic_type: int = 0,
                  aioe_flag: int = 3) -> bytes:
    """
    构造首帧 IseRequestStreaming（参数取自 E听说 真实首帧）。

        2  language     "en"
        3  paper        原文（真实首帧里是空，但带上无妨）
        4  encrypt      true
        5  audioData    音频（不能为空，否则 20001）
        6  sampleRate   16000
        7  format       "speex"
        8  endFlag      false
        9  isPsc        false
        10 topicType    0 = 句子（朗读句子用 0）
        11 engineParam  {resultStorage:true}
        12 content      原文
        13 aioeFlag     3
    """
    parts = b""
    parts += pb_bytes(1, build_base(access_token, device_id))
    parts += pb_str(2, "en")
    if text:
        parts += pb_bytes(3, text.encode("utf-8"))
    parts += pb_bool(4, True)
    if audio:
        parts += pb_bytes(5, audio)
    parts += pb_int(6, sample_rate)
    parts += pb_str(7, fmt)
    parts += pb_bool(8, end)
    parts += pb_bool(9, False)
    parts += pb_int(10, topic_type)
    parts += pb_bytes(11, build_engine_param())
    if text:
        parts += pb_str(12, text)
    parts += pb_int(13, aioe_flag)
    return parts


def parse_response(data: bytes) -> dict:
    """解 IseResponseStreaming"""
    top = pb_decode(data)
    out = {
        "code": _as_str(top.get(1)),
        "message": _as_str(top.get(2)),
        "sid": _as_str(top.get(3)),
        "xml": "",
        "endFlag": False,
    }
    d = top.get(4)
    if isinstance(d, bytes):
        sub = pb_decode(d)
        out["mode"] = _as_str(sub.get(1))
        xml = sub.get(2)
        if isinstance(xml, bytes):
            out["xml"] = xml.decode("utf-8", "replace")
        out["endFlag"] = bool(sub.get(4, 0))
    return out


def _as_str(v) -> str:
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return "" if v is None else str(v)


# ══════════════════ 高层接口 ══════════════════
def get_access_token() -> str:
    """从 E听说 页面拿 AI 评测 token（30 天有效）"""
    targets = cdp.list_targets()
    if not targets:
        return ""
    ws = targets[0]["webSocketDebuggerUrl"]
    js = ("(function(){try{"
          "var s=sessionStorage.getItem('__aiplat_token_config');"
          "if(!s)return '';"
          "return JSON.parse(s).accessToken||'';}catch(e){return '';}})()")
    val, _ = cdp.eval_js(ws, js)
    return val or ""


def score_audio(text: str, audio: bytes, access_token: str = "",
                category: str = "read_chapter",
                chunk_size: int = 6400,
                chunk_interval: float = 0.04,
                fmt: str = "pcm",
                sample_rate: int = 16000) -> dict:
    """
    提交音频评分。

    正确流程（对照 JS）：
        1. 首帧 = encodeInitialFrame：完整参数 + audioData + endFlag
        2. 中间帧 = encodeAudioFrame：只有 audioData
        3. 末帧 = encodeAudioFrame(audio, end=True)

    参数：
        audio      原始 PCM（16kHz / 16bit / 单声道）或 Speex
        chunk_size 分片大小，PC 端默认 6400
        chunk_interval 分片间隔，默认 40ms
        fmt        "pcm" 或 "speex"
    """
    token = access_token or get_access_token()
    if not token:
        return {"ok": False, "error": "没有 accessToken（E听说 需在运行）"}

    try:
        ws = WSClient(WS_URL, token)
    except Exception as e:
        return {"ok": False, "error": f"连接失败: {e}"}

    try:
        # ① 首帧：完整参数 + 第一块音频（服务端要求音频不能为空）
        first = audio[:chunk_size]
        ws.send_bin(build_request(token, text, first, end=False,
                                  sample_rate=sample_rate,
                                  fmt=fmt))

        # ② 中间帧：只有音频
        total = len(audio)
        i = chunk_size
        while i < total:
            chunk = audio[i:i + chunk_size]
            ws.send_bin(build_audio_frame(chunk, end=False))
            i += chunk_size
            time.sleep(chunk_interval)

        # ③ 末帧
        ws.send_bin(build_audio_frame(b"", end=True))

        # ④ 收结果
        result = {}
        t0 = time.time()
        while time.time() - t0 < 90:
            try:
                op, data = ws.recv()
            except socket.timeout:
                continue
            except Exception:
                break
            if op == 0x8:
                break
            if op != 0x2:
                continue
            r = parse_response(data)
            if r.get("code") and r["code"] != "000000":
                return {"ok": False, "code": r["code"],
                        "error": r.get("message", "")}
            if r.get("xml"):
                result = r
                if r.get("endFlag"):
                    break
        return _parse_score(result)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        ws.close()


def _parse_score(r: dict) -> dict:
    xml = r.get("xml") or ""
    if not xml:
        return {"ok": False, "error": r.get("message") or "无评分结果",
                "code": r.get("code")}

    def g(name, default="0"):
        m = re.search(rf'{name}="([^"]*)"', xml)
        return m.group(1) if m else default

    return {
        "ok": True,
        "code": r.get("code"),
        "total": float(g("total_score")),
        "accuracy": float(g("accuracy_score")),
        "fluency": float(g("fluency_score")),
        "integrity": float(g("integrity_score")),
        "rejected": g("is_rejected") == "true",
        "rejectType": g("reject_type"),
        "wordCount": int(g("word_count")),
        "wordsPerMin": float(g("words_per_min")),
        "xml": xml,
    }


if __name__ == "__main__":
    tok = get_access_token()
    print("accessToken:", (tok[:50] + "...") if tok else "(未取到)")
    print("长度:", len(tok))
