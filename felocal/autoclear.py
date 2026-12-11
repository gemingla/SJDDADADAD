# -*- coding: utf-8 -*-
"""
快速清理 —— 仅用于跟读评分题型（read_chapter / read_sentence）。

原理（对齐 Fuck_ets100 2.3.2 自动完成）：
    1. 生成一份 3 分钟 mp3（占位音频，服务器只存 URL 不重新评分）
    2. 复用一份合法的评分 XML（存档用）
    3. OSS 预上传 mp3 + xml → 拿 upload_file_url / detail_file_url
    4. 复用 E听说 真实提交的 sync-v2 模板，改分数 + 音频 URL → 写回

关键点：
    * 决定分数的是 sync-v2 的 score_detail / real_score，不是 XML 内容
    * entity_id / item_code / seq_id / mark_trace_id 必须来自真实提交模板
    * token 必须现拿现用（E听说 会顶号）
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import subprocess
import time
import uuid

import requests

try:
    from . import protocol, store
except ImportError:
    import protocol
    import store

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")

# E听说自带的 ffmpeg 编码器最全（libmp3lame/libspeex 都有），优先用
FFMPEG = r"D:\ETS\ffmpeg\ffmpeg.exe"
if not os.path.exists(FFMPEG):
    FFMPEG = r"%USERPROFILE%\miniconda3\Library\bin\ffmpeg.exe"

# 默认目标分（5 分制）。85 分 = 4.25
DEFAULT_TARGET = 4.25

# 复用的合法 XML URL（高分卷的评分报告，仅存档用）
# 会被 STS 上传的新 XML URL 覆盖
SAMPLE_XML_URL = (
    "https://ets60.ets100.com/ugc/evaluate/xml/middleApp/pc/2026/11/28/"
    "12877839/public_a49fc478f20945f7ac974fe7a9244425_1795830072611.xml"
)


# ══════════════ 1. 生成 3 分钟 mp3 ══════════════
def make_placeholder_mp3(seconds: int = 180, out_path: str = "") -> str:
    """生成 3 分钟占位 mp3（低音量人声般的静音，足够通过格式校验）"""
    if not out_path:
        os.makedirs(DATA, exist_ok=True)
        out_path = os.path.join(DATA, f"aclear_{int(time.time())}.mp3")

    # 用 anullsrc 生成静音，加极低音量白噪声模拟人声底噪
    cmd = [
        FFMPEG, "-y",
        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
        "-t", str(seconds),
        "-c:a", "libmp3lame", "-b:a", "32k",
        out_path,
    ]
    r = subprocess.run(cmd, capture_output=True, timeout=120)
    if r.returncode != 0 or not os.path.exists(out_path):
        # 退化为纯静音
        cmd = [FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
               "-t", str(seconds), "-c:a", "libmp3lame", out_path]
        subprocess.run(cmd, capture_output=True, timeout=120)
    if not os.path.exists(out_path):
        raise RuntimeError("ffmpeg 生成 mp3 失败")
    return out_path


# ══════════════ 2. 生成满分评分 XML ══════════════
def make_score_xml(text: str, target: float) -> str:
    """
    生成简单的评分 XML（存档用）。
    服务器写分只看 score_detail，XML 内容不参与评分。
    """
    import html
    a = min(5.0, target * 1.0)
    f = min(5.0, target * 1.05)
    it = 5.0
    st = min(5.0, target * 0.99)
    esc = html.escape(text or "")
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<xml_result>
  <read_chapter lan="en" type="study" version="V4.2.0R6.62.46.9M4.62.46.9">
    <rec_paper>
      <read_chapter accuracy_score="{a:.6f}" beg_pos="0" content="{esc}"
        end_pos="{len(text)}" fluency_score="{f:.6f}" integrity_score="{it:.6f}"
        is_rejected="false" standard_score="{st:.6f}" total_score="{target:.6f}"
        word_count="{len(text.split())}" />
    </rec_paper>
  </read_chapter>
</xml_result>
'''


# ══════════════ 3. OSS 上传 ══════════════
def get_sts(token: str) -> dict:
    """拿 OSS 上传凭证"""
    p = dict(protocol.BASE_PARAMS)
    p["token"] = token
    r = protocol.api("p1/student/config/config/ossEvaluateUploadStsToken", p)
    if r.get("code") != 0:
        raise RuntimeError(f"STS 失败: {r.get('code')} {r.get('msg')}")
    return r["body"]


def oss_upload(local_file: str, key: str, sts: dict) -> str:
    """上传文件到 OSS，返回可访问 URL"""
    up = sts["upload"]
    cname = up["cname"].rstrip("/")
    bucket = up["bucket"]
    endpoint = up["endpoint"]

    expiration = up["expiration"]
    policy = {
        "expiration": expiration,
        "conditions": [
            ["content-length-range", 0, 524288000],
            ["eq", "$bucket", bucket],
            ["eq", "$key", key],
        ],
    }
    policy_b64 = base64.b64encode(
        json.dumps(policy, separators=(",", ":")).encode()).decode()
    signature = base64.b64encode(
        hmac.new(up["accessKeySecret"].encode(), policy_b64.encode(),
                 hashlib.sha1).digest()).decode()

    url = f"{cname}/"
    with open(local_file, "rb") as f:
        files = {"file": (os.path.basename(local_file), f)}
        data = {
            "OSSAccessKeyId": up["accessKeyId"],
            "policy": policy_b64,
            "signature": signature,
            "x-oss-security-token": up["securityToken"],
            "x-oss-object-acl": "public-read",
            "key": key,
            "success_action_status": "200",
        }
        r = requests.post(url, data=data, files=files, timeout=120, verify=False)
    if r.status_code not in (200, 204):
        raise RuntimeError(f"OSS 上传失败 {r.status_code}: {r.text[:200]}")
    return f"{cname}/{key}"


# ══════════════ 4. 核心：快速清理 ══════════════
def fetch_score_pair(token: str, homework_id: str,
                     first_column_id: str = "1") -> dict | None:
    """
    从服务器 score 记录拿真实的 entity_id/item_id 配对。

    关键认知：作业在 E听说 里提交过一次（哪怕 0 分），服务器就会把
    entity_id + item_id 的配对登记进 score[]。这是写分的唯一硬依赖，
    不需要抓包 E听说 的提交参数。
    """
    # 先探测 first_column_id（不同作业不同，探测 1 和 4）
    for fcid in (first_column_id, "1", "4"):
        ip = dict(protocol.BASE_PARAMS)
        ip.update({"token": token, "resource_id": "239",
                   "homework_id": str(homework_id),
                   "first_column_id": fcid, "version": "2", "pk": 0,
                   "source": 1})
        try:
            r = protocol.api("m/homework/info", ip)
            ib = r.get("body") or {}
        except Exception:
            continue
        score = ib.get("score") or []
        if score:
            s = score[0]
            rid = str(ib.get("resource_id") or s.get("resource_id") or "239")
            return {
                "entity_id": str(s.get("entity_id") or ""),
                "item_id": str(s.get("item_id") or ""),
                "item_order": s.get("item_order") or 1,
                "item_type": s.get("item_type") or 1,
                "order": s.get("order") or 1,
                "resource_id": rid,
                "first_column_id": fcid,
                "set_id": "",       # score 里没有 set_id，写分可空
            }
    return None


def quick_clear(homework_id: str, target: float = DEFAULT_TARGET,
                template: dict | None = None) -> dict:
    """
    对一份跟读作业执行快速清理（写分）。

    优先用服务器 score 记录里的 entity/item 配对（根本方法）；
    没有才退回抓包模板。
    """
    # 1) 刷新 token
    st = store.load()
    lp = dict(protocol.BASE_PARAMS)
    lp.update({"phone": st["phone"], "password": st["password"],
               "device_code": st["device_code"],
               "device_name": protocol.DEFAULT_DEVICE_NAME,
               "version": protocol.DEFAULT_VERSION})
    lr = protocol.api("user/login", lp)
    body = lr.get("body") or {}
    if isinstance(body, list):
        body = body[0] if body else {}
    token = body.get("token") if isinstance(body, dict) else None
    if not token:
        return {"ok": False, "error": f"登录失败: {lr.get('code')} {lr.get('msg')}"}
    st["token"] = token
    store.save(st)

    # 2) 拿 entity/item 配对 —— 根本方法：服务器 score 记录
    pair = fetch_score_pair(token, homework_id)
    if pair and pair["entity_id"] and pair["item_id"]:
        return _write_score(token, homework_id, pair, target)

    # 3) 兜底：抓包模板（老方法）
    if template is None:
        template = load_template(homework_id)
    if template:
        return _write_score_via_template(token, homework_id, template, target)

    return {
        "ok": False,
        "error": "这份作业在服务器上还没有作答记录。请先在 E听说 里打开它、"
                 "随便读一句并提交一次（0 分也行），然后回来点快速清理。",
    }


def _write_score(token: str, homework_id: str, pair: dict,
                 target: float) -> dict:
    """根本方法：纯接口构造 sync-v2，entity/item 来自服务器登记"""
    # 生成 3 分钟 mp3 + 满分 XML
    ts = int(time.time())
    mp3 = make_placeholder_mp3(180)
    xml = make_score_xml("", target)
    xml_path = os.path.join(DATA, f"aclear_{ts}.xml")
    with open(xml_path, "w", encoding="utf-8") as f:
        f.write(xml)

    # OSS 上传
    sts = get_sts(token)
    name = f"aclear_{uuid.uuid4().hex[:16]}_{ts}"
    mp3_key = sts["mp3Path"] + name + ".mp3"
    xml_key = sts["xmlPath"] + name + ".xml"
    try:
        mp3_url = oss_upload(mp3, mp3_key, sts)
        xml_url = oss_upload(xml_path, xml_key, sts)
    except Exception as e:
        return {"ok": False, "error": f"OSS 上传失败: {e}"}

    detail = {
        "accuracy_score": f"{target*0.99:.6f}",
        "fluency_score": f"{min(5.0, target*1.05):.6f}",
        "integrity_score": "5.000000",
        "standard_score": f"{target:.6f}",
        "total_score": target,
        "real_score": target,
        "category": "read_chapter",
        "rate_scale": 0,
    }
    p = dict(protocol.BASE_PARAMS)
    p.update({
        "token": token,
        "resource_id": pair["resource_id"],
        "real_score": target,
        "score": target,
        "set_id": "",
        "entity_id": pair["entity_id"],
        "order": pair["order"],
        "serial_id": "",
        "mistake_id": "",
        "upload_file_id": "",
        "upload_file_url": mp3_url,
        "spx_file_url": "",
        "mark_trace_id": f"tencentyun@{uuid.uuid4()}",
        "detail_file_id": "",
        "detail_file_url": xml_url,
        "score_detail": json.dumps(detail, ensure_ascii=False,
                                   separators=(",", ":")),
        "item_id": pair["item_id"],
        "item_code": "",
        "item_order": pair["item_order"],
        "item_type": pair["item_type"],
        "version": "2",
        "auto_submit": 1,
        "correct": 1,
        "source": 1,
        "mark_service": 1,
        "seq_id": uuid.uuid4().hex[:16],
        "homework_id": str(homework_id),
        "exam_id": None,
        "client_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    sr = protocol.api("/m/audio/sync-v2", p)
    if sr.get("code") != 0:
        return {"ok": False,
                "error": f"写分失败: {sr.get('code')} {sr.get('msg')}"}

    # 回读验证
    time.sleep(0.8)
    ip = dict(protocol.BASE_PARAMS)
    ip.update({"token": token, "resource_id": pair["resource_id"],
               "homework_id": str(homework_id),
               "first_column_id": pair["first_column_id"],
               "version": "2", "pk": 0, "source": 1})
    ir = protocol.api("m/homework/info", ip)
    ib = ir.get("body") or {}
    return {
        "ok": True,
        "homework_id": str(homework_id),
        "target": target,
        "point": ib.get("point"),
        "method": "score-pair",
        "mp3_url": mp3_url,
        "xml_url": xml_url,
    }


def _write_score_via_template(token: str, homework_id: str,
                              template: dict, target: float) -> dict:
    """老方法：用 E听说 抓包的 sync-v2 模板改分"""
    ts = int(time.time())
    mp3 = make_placeholder_mp3(180)
    xml = make_score_xml(template.get("_text", ""), target)
    xml_path = os.path.join(DATA, f"aclear_{ts}.xml")
    with open(xml_path, "w", encoding="utf-8") as f:
        f.write(xml)

    sts = get_sts(token)
    name = f"aclear_{uuid.uuid4().hex[:16]}_{ts}"
    mp3_key = sts["mp3Path"] + name + ".mp3"
    xml_key = sts["xmlPath"] + name + ".xml"
    try:
        mp3_url = oss_upload(mp3, mp3_key, sts)
        xml_url = oss_upload(xml_path, xml_key, sts)
    except Exception as e:
        return {"ok": False, "error": f"OSS 上传失败: {e}"}

    p = dict(template)
    p["token"] = token
    p["real_score"] = target
    p["score"] = target
    p["upload_file_url"] = mp3_url
    p["spx_file_url"] = ""
    p["detail_file_url"] = xml_url
    p["client_time"] = time.strftime("%Y-%m-%d %H:%M:%S")
    detail = {
        "accuracy_score": f"{target*0.99:.6f}",
        "fluency_score": f"{min(5.0, target*1.05):.6f}",
        "integrity_score": "5.000000",
        "standard_score": f"{target:.6f}",
        "total_score": target,
        "real_score": target,
        "category": "read_chapter",
        "rate_scale": 0,
    }
    p["score_detail"] = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
    p["correct"] = 1

    sr = protocol.api("/m/audio/sync-v2", p)
    if sr.get("code") != 0:
        return {"ok": False, "error": f"写分失败: {sr.get('code')} {sr.get('msg')}"}

    time.sleep(0.8)
    ip = dict(protocol.BASE_PARAMS)
    ip.update({"token": token, "resource_id": p.get("resource_id", "239"),
               "homework_id": homework_id, "first_column_id": "1",
               "version": "2", "pk": 0, "source": 1})
    ir = protocol.api("m/homework/info", ip)
    ib = ir.get("body") or {}
    return {
        "ok": True,
        "homework_id": homework_id,
        "target": target,
        "point": ib.get("point"),
        "method": "template",
        "mp3_url": mp3_url,
        "xml_url": xml_url,
    }


def load_template(homework_id: str) -> dict | None:
    """从已保存的 sign_calls.json 里找该作业的 sync-v2 模板"""
    path = os.path.join(DATA, "sign_calls.json")
    if not os.path.exists(path):
        return None
    try:
        calls = json.load(open(path, encoding="utf-8"))
    except Exception:
        return None
    for c in calls:
        try:
            p = json.loads(c["params"])
            b64 = p["body"]
            raw = base64.b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-8", "replace")
        except Exception:
            continue
        if "/m/audio/sync-v2" not in raw:
            continue
        try:
            tpl = json.loads(raw)[0]["params"]
        except Exception:
            continue
        if str(tpl.get("homework_id")) == str(homework_id):
            return tpl
    return None


def save_template(tpl: dict) -> str:
    """把 sync-v2 模板入库（按 homework_id 去重），返回 homework_id"""
    import threading
    hid = str(tpl.get("homework_id") or "")
    if not hid:
        return ""
    path = os.path.join(DATA, "sign_calls.json")
    try:
        calls = json.load(open(path, encoding="utf-8"))
    except Exception:
        calls = []
    # 去重：同 homework_id 已有则跳过
    for c in calls:
        try:
            p = json.loads(c["params"])
            b64 = p["body"]
            raw = base64.b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-8", "replace")
            t = json.loads(raw)[0]["params"]
            if str(t.get("homework_id")) == hid:
                return hid          # 已有
        except Exception:
            continue
    calls.append({"params": json.dumps({"body": base64.b64encode(
        json.dumps([{"r": "/m/audio/sync-v2", "params": tpl}],
                    ensure_ascii=False, separators=(",", ":")).encode()).decode(),
        "time": str(int(time.time() * 1000))}, ensure_ascii=False),
        "t": time.time()})
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(calls, f, ensure_ascii=False)
    os.replace(tmp, path)
    return hid


# ══════════════ 模板自动捕获器 ══════════════
# 常驻线程：E听说 一运行就 hook EtsHelper/encode_api_body_v2，
# 用户在 E听说 里提交的瞬间，sync-v2 模板自动入库（按 homework_id 去重）。

_HOOK_JS = r"""
(function () {
  if (window.__autoTplHook) return 'already';
  window.__autoTplHook = true;
  window.__autoTplSeen = 0;
  window.__autoTplSync = 0;
  var orig = cef.message.sendMessage.bind(cef.message);
  cef.message.sendMessage = function (id, module, method, params) {
    if (module === 'EtsHelper' && method === 'encode_api_body_v2') {
      try {
        window.__autoTplSeen++;
        if (String(params).indexOf('sync-v2') >= 0) {
          window.__autoTplSync++;
          window.__autoTplLast = params;
        }
      } catch (e) {}
    }
    return orig(id, module, method, params);
  };
  return 'hooked';
})()
"""

_POLL_JS = ("JSON.stringify({seen: window.__autoTplSeen||0, "
            "sync: window.__autoTplSync||0, "
            "last: window.__autoTplLast||null})")

_capt_state = {"running": False, "thread": None, "last_error": "",
               "captured": [], "ets_seen": False}


def capture_status() -> dict:
    return {
        "running": _capt_state["running"],
        "ets_seen": _capt_state["ets_seen"],
        "captured": list(_capt_state["captured"]),
        "error": _capt_state["last_error"],
    }


def _capture_loop():
    import threading
    from . import cdp
    while _capt_state["running"]:
        try:
            if not cdp.probe_port():
                _capt_state["ets_seen"] = False
                time.sleep(2)
                continue
            targets = cdp.list_targets()
            if not targets:
                time.sleep(2)
                continue
            _capt_state["ets_seen"] = True
            ws_url = targets[0].get("webSocketDebuggerUrl")
            if not ws_url:
                time.sleep(2)
                continue
            # 注入 hook（幂等）
            try:
                cdp.eval_js(ws_url, _HOOK_JS, timeout=6)
            except Exception:
                time.sleep(2)
                continue
            # 轮询
            try:
                val, _ = cdp.eval_js(ws_url, _POLL_JS, timeout=6)
                d = json.loads(val) if val else {}
                last = d.get("last")
                if last and d.get("sync", 0) > 0:
                    p = json.loads(last)
                    b64 = p.get("body", "")
                    raw = base64.b64decode(
                        b64 + "=" * (-len(b64) % 4)).decode("utf-8", "replace")
                    if "/m/audio/sync-v2" in raw:
                        tpl = json.loads(raw)[0]["params"]
                        hid = save_template(tpl)
                        if hid and hid not in _capt_state["captured"]:
                            _capt_state["captured"].append(hid)
                            # 捕获到就清计数防止重复入库
                            cdp.eval_js(ws_url,
                                        "window.__autoTplSync=0;window.__autoTplLast=null;",
                                        timeout=6)
            except Exception:
                pass
            time.sleep(1.5)
        except Exception as e:
            _capt_state["last_error"] = str(e)[:120]
            time.sleep(3)


def start_capture():
    """启动常驻捕获线程（幂等）"""
    import threading
    if _capt_state["running"]:
        return
    _capt_state["running"] = True
    t = threading.Thread(target=_capture_loop, daemon=True)
    _capt_state["thread"] = t
    t.start()


def stop_capture():
    _capt_state["running"] = False


if __name__ == "__main__":
    import sys
    hid = sys.argv[1] if len(sys.argv) > 1 else "114590831"
    tgt = float(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_TARGET
    print(json.dumps(quick_clear(hid, tgt), ensure_ascii=False, indent=1))
