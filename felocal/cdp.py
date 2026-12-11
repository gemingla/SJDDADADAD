# -*- coding: utf-8 -*-
"""
通过 CDP（Chrome DevTools Protocol）读 E听说 的 DOM —— 最根本的方法。

重大发现（2026-11-28）：
    ETSShell 监听 127.0.0.1:10086，暴露完整 CDP 接口：
        GET  /json          列出所有页面（target）
        WS   ws://.../devtools/page/<id>   对页面执行 JS

    这意味着可以直接读 DOM、执行任意 JS，
    精确拿到「当前题型 / 当前小题 / 题目内容」，不用截图不用 OCR。
"""
from __future__ import annotations

import json
import re
import socket
import urllib.request

CDP_HOST = "127.0.0.1"
CDP_PORT = 10086


def list_targets(timeout: float = 5.0) -> list[dict]:
    """列出所有 CDP 页面"""
    url = f"http://{CDP_HOST}:{CDP_PORT}/json"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def probe_port() -> bool:
    """端口是否开着"""
    try:
        s = socket.create_connection((CDP_HOST, CDP_PORT), timeout=3)
        s.close()
        return True
    except Exception:
        return False


# ─────────── 极简 WebSocket 客户端（CDP 用） ───────────
class WS:
    """
    最小 WebSocket 实现，够 CDP 用。
    只支持文本帧、客户端掩码，不处理分片。
    """

    def __init__(self, url: str, timeout: float = 10.0):
        m = re.match(r"ws://([^:/]+):(\d+)(/.*)?", url)
        if not m:
            raise ValueError(f"bad ws url: {url}")
        host, port, path = m.group(1), int(m.group(2)), m.group(3) or "/"

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)

        key = "dGhlIHNhbXBsZSBub25jZQ=="
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self.sock.sendall(req.encode())

        # 读握手响应
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake failed")
            buf += chunk
        if b"101" not in buf.split(b"\r\n")[0]:
            raise ConnectionError(f"upgrade failed: {buf[:200]!r}")
        self._buf = buf.split(b"\r\n\r\n", 1)[1]

    def _send_frame(self, payload: bytes) -> None:
        import os as _os
        b1 = 0x81                      # FIN + text
        mask = _os.urandom(4)
        n = len(payload)
        header = bytes([b1])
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

    def recv_message(self) -> str:
        # 读帧头（跳过 ping/pong）
        while True:
            h = self._recv_exact(2)
            b1, b2 = h[0], h[1]
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = int.from_bytes(self._recv_exact(2), "big")
            elif length == 127:
                length = int.from_bytes(self._recv_exact(8), "big")
            mask = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length)
            if masked:
                payload = bytes(payload[i] ^ mask[i % 4]
                                for i in range(len(payload)))

            if opcode == 0x1:              # text
                return payload.decode("utf-8", "replace")
            if opcode == 0x8:              # close
                raise ConnectionError("ws closed")
            if opcode == 0x9:              # ping → pong
                self._send_frame(payload)
                continue
            # pong / binary，忽略

    def call(self, method: str, params: dict | None = None,
             msg_id: int = 1, wait: float = 10.0) -> dict:
        """发一条 CDP 命令，等对应 id 的响应"""
        import time as _t
        payload = {"id": msg_id, "method": method, "params": params or {}}
        self._send_frame(json.dumps(payload).encode())

        t0 = _t.time()
        while _t.time() - t0 < wait:
            msg = json.loads(self.recv_message())
            if msg.get("id") == msg_id:
                return msg
        raise TimeoutError(f"no response for {method}")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def eval_js(ws_url: str, expr: str, timeout: float = 10.0):
    """在页面里执行 JS，返回结果值"""
    ws = WS(ws_url, timeout=timeout)
    try:
        ws.call("Runtime.enable", msg_id=1, wait=timeout)
        r = ws.call("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": True,
        }, msg_id=2, wait=timeout)
        res = r.get("result", {})
        if "exceptionDetails" in res:
            return None, json.dumps(res["exceptionDetails"],
                                    ensure_ascii=False)[:400]
        return res.get("result", {}).get("value"), None
    finally:
        ws.close()


if __name__ == "__main__":
    print("CDP 端口 10086:", "开着" if probe_port() else "关闭")
    targets = list_targets()
    print(f"页面数: {len(targets)}")
    for t in targets:
        print(f"   [{t.get('type')}] {t.get('title','')[:44]!r}")
        print(f"      url: {t.get('url','')[:80]}")
        print(f"      ws:  {t.get('webSocketDebuggerUrl','')[:80]}")
