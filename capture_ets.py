# -*- coding: utf-8 -*-
"""
E听说 抓包脚本 —— 只抓 ets100 相关流量，落盘到 data/capture/。

用法：
    mitmdump -s capture_ets.py            （最常用）
    mitmdump -s capture_ets.py --set port=8888

为什么用 mitmdump 而不是 mitmproxy：
    mitmdump 是命令行版，不用交互界面，适合挂后台跑。

落盘内容：
    data/capture/flows.jsonl    每条请求/响应的关键字段（方便 grep/jq）
    data/capture/raw/<n>.json   完整 body（用于分析结构）
    data/capture/sync_v2.jsonl  做题同步请求（entity_id + order，最关键）
    data/capture/zips.txt       CDN 资源包下载记录
"""
import json
import os
import time
from mitmproxy import ctx, http

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "capture")
RAW = os.path.join(OUT, "raw")
os.makedirs(RAW, exist_ok=True)

FLOWS = os.path.join(OUT, "flows.jsonl")
SYNC = os.path.join(OUT, "sync_v2.jsonl")
ZIPS = os.path.join(OUT, "zips.txt")

# 只关心这些域名，避免把全网流量都存下来
HOSTS = ("ets100.com", "ets100.cn", "changyan.com", "iflytek.com", "iFLYTEK")

# API 路径关键字（命中就存完整 body）
API_KEYS = (
    "homework", "audio", "sync", "struct", "ppr", "checkstart",
    "score", "submit", "ecard", "user/login", "set-use-time",
    "report-score", "pre-upload", "oss-config", "file",
)

_counter = {"n": 0}


def _match_host(host: str) -> bool:
    h = (host or "").lower()
    return any(k.lower() in h for k in HOSTS)


def _is_api(path: str) -> bool:
    p = (path or "").lower()
    return any(k in p for k in API_KEYS)


def _decode(raw: bytes) -> str:
    """原始字节 → 文本。会先处理 gzip / brotli 压缩。"""
    if not raw:
        return ""
    data = raw
    # mitmproxy 有时不自动解压，这里兜底
    try:
        import gzip
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
    except Exception:
        pass
    try:
        import brotli
        if data[:4] in (b"\x8b\x02\x80\x24",) or data[:1] == b"\x1b":
            data = brotli.decompress(data)
    except Exception:
        pass
    for enc in ("utf-8", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data[:4000].decode("utf-8", "replace")


def _json_body(text: str):
    """官方 body 是 base64 或 JSON 数组，尝试解出业务体"""
    import base64
    t = text.strip()
    # 1) 直接 JSON
    try:
        return json.loads(t)
    except Exception:
        pass
    # 2) {"body": "<base64>", "head": {...}} 形式
    try:
        obj = json.loads(t)
        b = obj.get("body")
        if isinstance(b, str):
            dec = base64.b64decode(b).decode("utf-8", "replace")
            try:
                return json.loads(dec)
            except Exception:
                return {"_decoded": dec[:3000]}
    except Exception:
        pass
    return None


def request(flow: http.HTTPFlow) -> None:
    host = flow.request.pretty_host
    if not _match_host(host):
        return

    path = flow.request.path
    _counter["n"] += 1
    n = _counter["n"]

    req_text = _decode(flow.request.raw_content)
    req_json = _json_body(req_text)

    # 判断来源：E听说 客户端 vs 我的脚本
    ua = (flow.request.headers.get("user-agent") or "").lower()
    is_client = ("etsshell" in ua or "libcurl-agent" not in ua
                 or "qt" in ua or "electron" in ua)
    src = "CLIENT" if is_client and "python" not in ua else "SCRIPT"

    rec = {
        "ts": round(time.time(), 3),
        "n": n,
        "src": src,
        "ua": (flow.request.headers.get("user-agent") or "")[:80],
        "host": host,
        "method": flow.request.method,
        "path": path,
        "reqLen": len(flow.request.raw_content or b""),
        "reqBody": (req_json if req_json is not None
                    else req_text[:2000]) if req_text else None,
    }
    flow.metadata["_ets_rec"] = rec

    # CDN 资源包单独记
    if ".zip" in path.lower() and "cdn" in host.lower():
        with open(ZIPS, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} [{src}] {flow.request.url}\n")

    # 做题同步请求：最关键
    if "sync" in path.lower():
        with open(SYNC, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        ctx.log.warn(f"[ETS] ★ {src} sync n={n} {path}")
    elif _is_api(path):
        ctx.log.warn(f"[ETS] {src} n={n} {flow.request.method} {path}")


def response(flow: http.HTTPFlow) -> None:
    host = flow.request.pretty_host
    if not _match_host(host):
        return

    rec = flow.metadata.get("_ets_rec")
    if not rec:
        return

    path = flow.request.path
    resp_text = _decode(flow.response.raw_content)
    resp_json = _json_body(resp_text)

    rec["status"] = flow.response.status_code
    rec["respLen"] = len(flow.response.raw_content or b"")
    rec["respBody"] = (resp_json if resp_json is not None
                       else resp_text[:3000]) if resp_text else None

    # 完整 body 单独落盘，便于深挖结构
    if _is_api(path) and resp_text:
        name = f"{rec['n']:04d}_{path.strip('/').replace('/', '_')[:60]}.json"
        try:
            with open(os.path.join(RAW, name), "w", encoding="utf-8") as f:
                json.dump({
                    "request": {
                        "url": flow.request.url,
                        "method": flow.request.method,
                        "headers": dict(flow.request.headers),
                        "body": rec["reqBody"],
                    },
                    "response": {
                        "status": rec["status"],
                        "headers": dict(flow.response.headers),
                        "body": rec["respBody"],
                    },
                }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            ctx.log.warn(f"[ETS] 写 raw 失败: {e}")

    with open(FLOWS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def done() -> None:
    ctx.log.warn(f"[ETS] 抓包结束，共 {os.path.getsize(FLOWS) if os.path.exists(FLOWS) else 0} 字节 flows")
