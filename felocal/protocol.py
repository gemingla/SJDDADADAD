# -*- coding: utf-8 -*-
"""
ETS100 协议层 —— 请求签名、登录、账号、作业、资源包下载解密。

全部按 Fuck_ets100 v2.4.1 公开文档与反编译源码重实现，不依赖任何第三方后端。

关键点：
  * 签名 = MD5("grlx" + 时间戳 + base64(业务JSON数组) + SECRET_KEY)
  * 响应可能是对象也可能是数组，统一取第一个元素
  * device_code 必须长期稳定（33 字符，16|16）
  * /user/login 会触发风控 1013（尝试次数太多），此时应走畅言网页登录
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import random
import time
import zipfile
from dataclasses import dataclass, field
from typing import Any

import requests
import urllib3

urllib3.disable_warnings()

# ─────────────────────────── 常量 ───────────────────────────
API_BASE = "https://api.ets100.com"
CDN_BASE = "https://cdn.subject.ets100.com"
TEMPLATE_CDN = "https://cdn.subject.ets100.com/made/"
PID = "grlx"
SECRET_KEY = "555ffbe95ccf4e9535a110170b445ab8"
FOOTER_SIZE = 336
UA = "libcurl-agent/1.0"
TIMEOUT = 30

# 固定请求常量
DEFAULT_SN = "test"
DEFAULT_VERSION = "3"
DEFAULT_REBIND_VERSION = "2"
DEFAULT_SYSTEM = "4"
DEFAULT_CLIENT_VERSION = "5.4.5"
DEFAULT_DEVICE_NAME = "DESKTOP"
DEFAULT_REBIND_DEVICE_NAME = "1337"
DEFAULT_LOCAL_IP = "127.0.0.1"

BASE_PARAMS = {
    "sn": DEFAULT_SN,
    "version": DEFAULT_VERSION,
    "local_ip": DEFAULT_LOCAL_IP,
    "system": DEFAULT_SYSTEM,
    "global_client_version": DEFAULT_CLIENT_VERSION,
    "sign_response": 1,
}


# ─────────────────────────── 异常 ───────────────────────────
class EtsError(Exception):
    """带业务码的接口错误"""

    def __init__(self, code: int | None, msg: str, raw: Any = None):
        self.code = code
        self.msg = msg
        self.raw = raw
        super().__init__(f"[{code}] {msg}")


class RiskControlError(EtsError):
    """1013：尝试次数太多，需要人机验证"""


class DeviceBindRequired(EtsError):
    """30014：设备未绑定"""


# ─────────────────────────── 签名与请求 ───────────────────────────
def compact_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def md5_hex(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def build_payload(route: str, params: dict) -> str:
    ts = int(time.time())
    body_json = compact_json([{"r": route, "params": params}])
    body_b64 = base64.b64encode(body_json.encode("utf-8")).decode("ascii")
    sign = md5_hex(PID + str(ts) + body_b64 + SECRET_KEY)
    return compact_json({
        "body": body_b64,
        "head": {"version": "1.0", "sign": sign, "pid": PID, "time": ts},
    })


def _norm_code(code: Any) -> int | None:
    """业务码统一成 int：官方有时返 "0" 有时返 0"""
    if code is None or code == "":
        return None
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


# 日志目录：把每次请求的原始响应存下来，出问题能直接看
_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "data", "logs")


def _log_raw(route: str, text: str) -> None:
    try:
        os.makedirs(_LOG_DIR, exist_ok=True)
        path = os.path.join(_LOG_DIR, "responses.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {route} -> {text[:2000]}\n")
    except Exception:
        pass


def api(route: str, params: dict, *, retries: int = 2) -> dict:
    """发一个签名请求，返回响应 dict（已解数组包装、已统一编码）"""
    url = f"{API_BASE}/{route.lstrip('/')}"
    payload = build_payload(route, params)
    last_err: Exception | None = None

    for attempt in range(retries + 1):
        try:
            r = requests.post(
                url,
                data=payload.encode("utf-8"),
                headers={
                    "User-Agent": UA,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "*/*",
                },
                timeout=TIMEOUT,
                verify=False,
            )
            r.raise_for_status()
        except Exception as e:          # 网络层
            last_err = e
            if attempt < retries:
                time.sleep(1.2 * (attempt + 1))
                continue
            raise EtsError(None, f"网络请求失败: {e}") from e

        # 服务端不返 charset，必须自己解 UTF-8
        try:
            text = r.content.decode("utf-8")
        except UnicodeDecodeError:
            text = r.content.decode("gbk", "replace")
        text = text.strip()
        _log_raw(route, text)

        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise EtsError(None, f"响应不是 JSON: {text[:200]}")

        # 官方响应经常外包一层数组：[{...}]
        if isinstance(data, list):
            data = data[0] if data and isinstance(data[0], dict) else {}

        code = _norm_code(data.get("code"))
        # 业务异常分流
        if code == 1013:
            raise RiskControlError(code, data.get("msg") or "尝试次数太多，请完成验证后再试", data)
        if code == 30014:
            raise DeviceBindRequired(code, data.get("msg") or "设备需要绑定", data)
        return data

    raise EtsError(None, f"重试耗尽: {last_err}")


def body_dict(resp: dict) -> dict:
    """
    安全地取 body 字段并保证是 dict。
    官方同一接口有时返回 {}，有时返回 [{...}]，有时返回 {"0": {...}}，
    这里统一压成 dict；纯列表形式的留给调用方自己用 body_list()。
    """
    body = resp.get("body")
    if isinstance(body, dict):
        return body
    if isinstance(body, list):
        for x in body:
            if isinstance(x, dict):
                return x
        return {}
    return {}


def body_list(resp: dict) -> list[dict]:
    """
    取 body 并保证是 dict 列表。

    官方 m/ecard/list 的真实形态是索引表 + 附带字段：
        {"0": {...}, "1": {...}, "2": {...}, "3": {...}, "data": []}
    所以不能只看「值是不是全 dict」，必须只挑数字键。
    """
    body = resp.get("body")
    if isinstance(body, list):
        return [x for x in body if isinstance(x, dict)]
    if not isinstance(body, dict):
        return []

    # 优先：纯数字键组成的索引表
    indexed = [(k, v) for k, v in body.items()
               if str(k).isdigit() and isinstance(v, dict)]
    if indexed:
        return [v for _, v in sorted(indexed, key=lambda kv: int(kv[0]))]

    # 其次：body.data 是数组（作业列表常这样）
    data = body.get("data")
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        idx = [(k, v) for k, v in data.items()
               if str(k).isdigit() and isinstance(v, dict)]
        if idx:
            return [v for _, v in sorted(idx, key=lambda kv: int(kv[0]))]

    # 最后：body 本身就是单条记录
    return [body] if body else []


# ─────────────────────────── 设备码 ───────────────────────────
def new_device_code() -> str:
    """33 字符：16|16。官方 Android 实现也是随机生成后持久化。"""

    def seg() -> str:
        s = "".join(random.choice("0123456789abcdef") for _ in range(16))
        return hashlib.md5(s.encode()).hexdigest().upper()[8:24]

    return f"{seg()}|{seg()}"


# ─────────────────────────── 登录 ───────────────────────────
def login_password(phone: str, password: str, device_code: str) -> dict:
    """手机号 + 密码登录。成功返回 {'token':...}，1013 抛 RiskControlError。"""
    p = dict(BASE_PARAMS)
    p.update({
        "phone": phone,
        "password": password,
        "device_code": device_code,
        "device_name": DEFAULT_DEVICE_NAME,
    })
    resp = api("user/login", p)
    code = resp.get("code")
    if code not in (0, None):
        raise EtsError(code, resp.get("msg") or "登录失败", resp)
    body = body_dict(resp)
    if not body.get("token"):
        raise EtsError(code, "服务端没返回 token", resp)
    return body


def bind_device(phone: str, password: str, device_code: str) -> dict:
    """code=30014 后的设备绑定，成功后直接给 token"""
    p = dict(BASE_PARAMS)
    p.update({
        "version": DEFAULT_REBIND_VERSION,
        "phone": phone,
        "email": "",
        "password": password,
        "code": "0",
        "device_name": DEFAULT_REBIND_DEVICE_NAME,
        "device_code": device_code,
    })
    resp = api("user/rebind-code", p)
    code = resp.get("code")
    if code not in (0, None):
        raise EtsError(code, resp.get("msg") or "设备绑定失败", resp)
    return body_dict(resp)


def login_changyan(uid: str, captcha_result: str, device_code: str) -> dict:
    """
    畅言通行证换 ETS100 token。
    uid / captcha_result 来自 pass.changyan.com 的 /login/checkLogin 响应。
    """
    p = {
        "sn": DEFAULT_SN,
        "login": uid,
        "user_id": uid,
        "suc_user_token": captcha_result,
        "device_code": device_code,
        "device_name": "Android",
        "suc_device_name": "Other",
        "os_type": "android",
        "system": DEFAULT_SYSTEM,
        "global_client_version": "",
        "sign_response": 1,
    }
    resp = api("user/login-zt", p)
    code = resp.get("code")
    if code not in (0, None):
        raise EtsError(code, resp.get("msg") or "畅言登录换取 token 失败", resp)
    body = body_dict(resp)
    if not body.get("token"):
        raise EtsError(code, "服务端没返回 token", resp)
    return body


def refresh_token(token: str) -> str:
    """轻量刷新：/user/rebind-code 只带 token"""
    resp = api("user/rebind-code", {
        "token": token,
        "version": DEFAULT_REBIND_VERSION,
        "system": DEFAULT_SYSTEM,
    })
    body = body_dict(resp)
    return body.get("token") or token


# ─────────────────────────── 账号 ───────────────────────────
@dataclass
class Ecard:
    raw: dict

    @property
    def id(self) -> str:
        return str(self.raw.get("id") or "")

    @property
    def parent_id(self) -> str:
        return str(self.raw.get("parent_id") or "")

    @property
    def name(self) -> str:
        return str(self.raw.get("name") or self.raw.get("grade") or "未命名")

    @property
    def grade(self) -> str:
        return str(self.raw.get("grade") or "")

    @property
    def class_id(self) -> str:
        return str(self.raw.get("class_id") or "")

    @property
    def valid(self) -> bool:
        return (
            str(self.raw.get("status")) == "0"
            and str(self.raw.get("out_of_date", "0")) == "0"
            and bool(self.class_id)
        )

    def label(self) -> str:
        return f"{self.name} · {self.grade} · class {self.class_id}"


def list_ecards(token: str) -> list[Ecard]:
    p = dict(BASE_PARAMS)
    p["token"] = token
    resp = api("m/ecard/list", p)
    return [Ecard(v) for v in body_list(resp)]


def pick_valid(ecards: list[Ecard]) -> list[Ecard]:
    valid = [e for e in ecards if e.valid]
    return valid or [e for e in ecards if e.parent_id]


# ─────────────────────────── 作业 ───────────────────────────
@dataclass
class Homework:
    name: str
    contents: list[dict]
    raw: dict = field(default_factory=dict)

    @property
    def section_count(self) -> int:
        return len(self.contents)

    @property
    def id(self) -> str:
        return str(self.raw.get("id") or "")

    def _ts(self, key: str) -> int | None:
        v = self.raw.get(key)
        try:
            n = int(v)
        except (TypeError, ValueError):
            return None
        return n if n > 0 else None

    @property
    def begin_ts(self) -> int | None:
        return self._ts("begin")

    @property
    def end_ts(self) -> int | None:
        return self._ts("end")

    @property
    def total_point(self) -> float:
        try:
            return round(float(self.raw.get("total_point") or 0), 1)
        except (TypeError, ValueError):
            return 0.0

    @property
    def my_point(self) -> float | None:
        """已得分；返回 None 表示还没做"""
        v = self.raw.get("point")
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return round(f, 1)

    @property
    def avg_point(self) -> float | None:
        """班级平均分"""
        v = self.raw.get("avg_point")
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return round(f, 1) if f > 0 else None

    @property
    def complete_pct(self) -> int:
        try:
            return int(float(self.raw.get("complete") or 0))
        except (TypeError, ValueError):
            return 0

    @property
    def need_redo(self) -> bool:
        return bool(self.raw.get("need_redo"))

    @property
    def pass_line(self) -> float:
        try:
            return float(self.raw.get("pass_line") or 0)
        except (TypeError, ValueError):
            return 0.0

    @property
    def column(self) -> str:
        """题型分类列，如「同步课文」「听说模拟」「单元测试」"""
        return str(self.raw.get("first_column_name") or self.raw.get("column") or "")

    @property
    def unit(self) -> str:
        return str(self.raw.get("unit_name") or "")

    def status_label(self) -> str:
        """
        作业状态。官方没有直接给「未做 / 已交 / 已批」，
        用 point / complete / need_redo 组合推断。
        """
        p = self.my_point
        if p is None or p == 0:
            return "未完成"
        if self.need_redo:
            return "待重做"
        return "已完成"

    def score_state(self) -> str:
        """得分状态：full / pass / fail / none"""
        p = self.my_point
        if p is None or p == 0 or self.total_point <= 0:
            return "none"
        ratio = p / self.total_point
        if ratio >= 0.999:
            return "full"
        if ratio >= (self.pass_line or 0.6):
            return "pass"
        return "fail"


def homework_payload(h: Homework) -> dict:
    """给前端用的作业元数据（不含 contents，避免响应过大）"""
    return {
        "name": h.name,
        "id": h.id,
        "sections": h.section_count,
        "column": h.column,
        "unit": h.unit,
        "begin": h.begin_ts,
        "end": h.end_ts,
        "total": h.total_point,
        "point": h.my_point,
        "avg": h.avg_point,
        "complete": h.complete_pct,
        "needRedo": h.need_redo,
        "passLine": h.pass_line,
        "status": h.status_label(),
        "scoreState": h.score_state(),
        "groups": [str(c.get("group_name") or "") for c in h.contents],
    }


# ─────────────────────── 作业详情（真实分数来源） ───────────────────────
def homework_info(token: str, homework_id: str, resource_id: str = "",
                  parent_account_id: str = "") -> dict:
    """
    POST /m/homework/info —— 这是唯一可信的分数来源。

    为什么不能直接用列表里的 point：
        列表 `point` 对某些题型是「按题计分」的中间量
        （例：Unit 6 列表给 4.1，详情给 81.8，官方 App 显示 82）。
        total_point 也要用详情里的。

    返回归一化后的字段：
        point / total / avg_ratio / submit / pass / use_time
        create_time / submit_time / complete / star_count / status
    """
    params = dict(BASE_PARAMS)
    params.update({
        "token": token,
        "version": "2",
        "homework_id": int(homework_id) if str(homework_id).isdigit() else homework_id,
        "resource_id": str(resource_id or ""),
    })
    if parent_account_id:
        params["parent_account_id"] = parent_account_id

    resp = api("m/homework/info", params)
    code = _norm_code(resp.get("code"))
    if code not in (0, None):
        raise EtsError(code, resp.get("msg") or "读取作业详情失败", resp)

    b = body_dict(resp)

    def num(key, default=0.0):
        try:
            return float(b.get(key) or default)
        except (TypeError, ValueError):
            return default

    def integer(key, default=0):
        try:
            return int(float(b.get(key) or default))
        except (TypeError, ValueError):
            return default

    return {
        "point": round(num("point"), 1),
        "total": round(num("total_point"), 1),
        # 详情里的 avg_point 是 0~1 的比例，不是分数
        "avgRatio": round(num("avg_point"), 4),
        "submit": integer("submit"),
        "pass": integer("pass"),
        "useTime": integer("use_time"),
        "complete": integer("complete"),
        "practiseCount": integer("practise_count"),
        "createTime": str(b.get("create_time") or ""),
        "submitTime": str(b.get("submit_time") or ""),
        "starCount": integer("star_count"),
        "status": integer("status"),
        "seqId": str(b.get("seq_id") or ""),
        "dimension": b.get("dimension_score") or {},
        "raw": b,
    }


def list_homeworks(token: str, parent_account_id: str,
                   status: str = "1") -> tuple[str, list[Homework]]:
    """
    拉作业列表。

    status 语义（实测确认，这是官方 App 三个 tab 的来源）：
        "1"  待完成   —— App 里「待完成 N」的 N 就是这个的条数
        "2"  全部历史 —— 返回该班级所有作业（实测 48 份）
        "0" / "3" / "4"  实测与 "1" 相同或为空，不要用
    """
    p = dict(BASE_PARAMS)
    p.update({
        "token": token,
        "parent_account_id": parent_account_id,
        "limit": "0",
        "status": str(status),
        "offset": "0",
        "max_end_time": "",
        "max_homework_id": "",
        "min_end_time": "",
        "min_homework_id": "",
        "get_to_do_count": 1,
        "show_old_homework": 1,
        "parent_homework_id": "",
        "get_all_count": 1,
        "check_pass": 1,
        "get_to_overtime_count": 1,
    })
    resp = api("g/homework/list", p)
    code = resp.get("code")
    if code == 80004:
        raise EtsError(code, "没有找到有效班级（多半是选到了过期年级，换个账号）", resp)
    if code not in (0, None):
        raise EtsError(code, resp.get("msg") or "拉取作业列表失败", resp)

    body = body_dict(resp)
    base_url = body.get("base_url") or CDN_BASE
    items: list[Homework] = []
    data_arr = body.get("data")
    if isinstance(data_arr, dict):
        data_arr = [v for _, v in sorted(data_arr.items(), key=lambda kv: str(kv[0]))]
    for it in (data_arr or []):
        if not isinstance(it, dict):
            continue
        struct = it.get("struct")
        contents = (struct.get("contents") if isinstance(struct, dict) else None) or []
        items.append(Homework(name=it.get("name") or "未命名作业", contents=contents, raw=it))
    return base_url, items


# ─────────────────────────── 资源包 ───────────────────────────
def build_zip_url(base_url: str, content_url: str) -> str:
    if content_url.startswith(("http://", "https://")):
        return content_url.replace("http://", "https://", 1)
    base = (base_url or CDN_BASE).replace("http://", "https://", 1).rstrip("/")
    path = content_url if content_url.startswith("/") else "/" + content_url
    return base + path


def zip_password(zip_bytes: bytes) -> str:
    """尾部 336 字节里藏 seed，双 MD5 拼出 64 位密码"""
    if len(zip_bytes) < FOOTER_SIZE:
        raise ValueError("ZIP 太小，取不到尾部数据")
    footer = zip_bytes[-FOOTER_SIZE:]
    if not (footer[0:8] == b"MSTCHINA" or footer[144:149] == b"EPLAT"):
        raise ValueError("尾部签名不匹配，可能不是 ETS100 加密资源包")
    seed = footer[16:144]
    first = hashlib.md5(seed).hexdigest().upper()
    second = hashlib.md5(first.encode("ascii")).hexdigest().upper()
    return first + second


def fetch_zip(url: str, cache_path: str | None = None) -> bytes:
    if cache_path and os.path.exists(cache_path) and os.path.getsize(cache_path) > 4:
        with open(cache_path, "rb") as f:
            return f.read()

    last: Exception | None = None
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Accept": "*/*"},
                             timeout=60, verify=False)
            r.raise_for_status()
            data = r.content
            if data[:4] not in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
                raise ValueError("下载内容不是 ZIP（可能拿到错误页）")
            if cache_path:
                os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                with open(cache_path, "wb") as f:
                    f.write(data)
            return data
        except Exception as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise ValueError(f"下载失败: {last}")


def unzip_to(zip_bytes: bytes, password: str, outdir: str) -> str:
    """解密解压。ETS100 两种加密都可能出现，AES 与 ZipCrypto 都试。"""
    os.makedirs(outdir, exist_ok=True)
    pwd = password.encode("utf-8")

    try:
        import pyzipper
        with pyzipper.AESZipFile(io.BytesIO(zip_bytes)) as zf:
            zf.setpassword(pwd)
            zf.extractall(outdir)
        return outdir
    except Exception:
        pass

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        zf.extractall(outdir, pwd=pwd)
    return outdir


def find_content_json(root: str) -> str | None:
    direct = os.path.join(root, "content.json")
    if os.path.exists(direct):
        return direct
    for dp, _, fs in os.walk(root):
        if "content.json" in fs:
            return os.path.join(dp, "content.json")
    return None
