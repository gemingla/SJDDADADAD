# -*- coding: utf-8 -*-
"""
畅言通行证网页登录 —— 绕开 /user/login 的 1013 风控。

为什么会走到这条路：
  ETS100 的 /user/login 有尝试次数限制，密码错几次就返回
  `{"code":1013,"msg":"尝试次数太多，请完成验证后再试"}`，
  而官方 App 里补验证的接口（/user/captcha 等）在本体里已经下线，
  全部返回 `NO_PROVIDER_CODE`。也就是说这条路被彻底堵死了。

  但官方还给了一条企业/通行证登录：走 pass.changyan.com 网页登录，
  拦截 /login/checkLogin 拿到 uid + captchaResult，
  再调 /user/login-zt 换 ETS100 token。这条路没有 1013。

实现方式：起一个本地 Chromium（Playwright），加载畅言登录页，
注入 JS 钩住 jQuery 的 ajaxComplete，捕获 checkLogin 的响应体，
把 uid / captchaResult 交回来。
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable

LOGIN_URL = (
    "https://pass.changyan.com/login"
    "?nextpage=aHR0cHM6Ly93d3cuZXRzMTAwLmNvbS9sb2dpbkNoZWNrLmh0bWw="
    "&customConfig=e2hpZGRlbl9tb2R1bGU6ICJoZWFkZXIsdGFpbCxsb2dpbkJ5VmVyaWZ5Q29kZSxyZWdpc3Rlcixsb2dpbkJ5VGhpcmRMb2dpbiIscHJvZHVjdF9hcHB5a2V5OiJxaW5nZGFvX2V0cyIsIm5lZWRUaWNrZXQiOiJ0cnVlIiwibG9naW5fbm90QXV0byI6InRydWUifQ=="
    "&from=ew&appId=pass6port18"
)

# 与官方 Android WebView 一致的手机 UA
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 16; PLC110 Build/BP2A.250605.015) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.7778.120 Mobile Safari/537.36"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 注入到页面的钩子：只关心 /login/checkLogin
CAPTURE_JS = r"""
(function () {
    if (window.__feHookInstalled) return;
    window.__feHookInstalled = true;

    function push(payload) {
        try { window.__feCapture && window.__feCapture(JSON.stringify(payload)); }
        catch (e) {}
    }

    function grab(url, method, reqParams, status, body) {
        if (!url || String(url).indexOf('/login/checkLogin') === -1) return;
        push({url: url, method: method || 'POST', status: status,
              requestParams: reqParams || {}, responseBody: body || ''});
    }

    // 1) jQuery 路径
    if (window.jQuery) {
        window.jQuery(document).ajaxComplete(function (ev, xhr, settings) {
            if (!settings || !settings.url) return;
            var params = {};
            if (settings.data) {
                if (typeof settings.data === 'string') {
                    try {
                        new URLSearchParams(settings.data).forEach(function (v, k) { params[k] = v; });
                    } catch (e) {}
                } else {
                    params = settings.data;
                }
            }
            grab(settings.url, settings.type, params, xhr.status, xhr.responseText);
        });
    }

    // 2) fetch 路径（兜底）
    var origFetch = window.fetch;
    if (origFetch) {
        window.fetch = function (input, init) {
            var url = (typeof input === 'string') ? input : (input && input.url);
            return origFetch.apply(this, arguments).then(function (resp) {
                try {
                    if (url && String(url).indexOf('/login/checkLogin') !== -1) {
                        resp.clone().text().then(function (t) {
                            grab(url, (init && init.method) || 'GET', {}, resp.status, t);
                        });
                    }
                } catch (e) {}
                return resp;
            });
        };
    }

    // 3) XHR 路径（兜底）
    var origOpen = XMLHttpRequest.prototype.open;
    var origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u) {
        this.__feUrl = u; this.__feMethod = m;
        return origOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function (body) {
        var self = this;
        this.addEventListener('load', function () {
            var params = {};
            if (typeof body === 'string') {
                try { new URLSearchParams(body).forEach(function (v, k) { params[k] = v; }); } catch (e) {}
            }
            grab(self.__feUrl, self.__feMethod, params, self.status, self.responseText);
        });
        return origSend.apply(this, arguments);
    };
})();
"""


class ChangyanSession:
    """
    一个可交互的登录会话。

    用法：
        s = ChangyanSession()
        s.start()                 # 起浏览器，打开登录页
        s.fill(phone, password)   # 预填（可选）
        result = s.wait(timeout)  # 等用户把验证码点完
        s.close()

    result = {"uid": "...", "captchaResult": "...", "raw": {...}}
    """

    def __init__(self, headless: bool = False, mobile: bool = False):
        self.headless = headless
        self.mobile = mobile
        self._pw = None
        self._browser = None
        self._ctx = None
        self.page = None
        self.result: dict | None = None
        self.error: str | None = None
        self.logs: list[str] = []
        self._lock = threading.Lock()

    # ---------- 生命周期 ----------
    def start(self) -> None:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self.headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        self._ctx = self._browser.new_context(
            user_agent=MOBILE_UA if self.mobile else DESKTOP_UA,
            locale="zh-CN",
            viewport={"width": 420, "height": 860} if self.mobile else {"width": 1280, "height": 900},
        )
        self._ctx.expose_binding("__feCapture", self._on_capture)
        self.page = self._ctx.new_page()
        self.page.on("framenavigated", lambda f: self._inject())
        self.page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        self.page.wait_for_timeout(1500)
        self._inject()
        self.log("已打开畅言登录页")

    def _inject(self) -> None:
        try:
            if self.page:
                self.page.add_script_tag(content=CAPTURE_JS)
        except Exception:
            pass

    def _on_capture(self, source, payload: str) -> None:
        try:
            data = json.loads(payload)
        except Exception:
            return

        body = data.get("responseBody") or ""
        parsed = None
        try:
            parsed = json.loads(body)
        except Exception:
            # 有时是 JSONP / 兜底 eval 包裹
            m = re.search(r"\{.*\}", body, re.S)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                except Exception:
                    parsed = None

        if not isinstance(parsed, dict):
            return

        code = parsed.get("Code", parsed.get("code"))
        if code not in (0, "0"):
            msg = parsed.get("Msg") or parsed.get("msg") or "登录未成功"
            self.log(f"checkLogin 返回 Code={code} {msg}")
            return

        raw_data = parsed.get("Data") or parsed.get("data")
        if isinstance(raw_data, str):
            try:
                raw_data = json.loads(raw_data)
            except Exception:
                return
        if not isinstance(raw_data, dict):
            return

        uid = str(raw_data.get("uid") or "")
        token = str(raw_data.get("captchaResult") or "")
        if not uid or not token:
            self.log("checkLogin 缺 uid / captchaResult")
            return

        with self._lock:
            self.result = {"uid": uid, "captchaResult": token, "raw": raw_data}
        self.log(f"已捕获登录凭据 uid={uid[:8]}…")

    def log(self, msg: str) -> None:
        self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
        if len(self.logs) > 200:
            del self.logs[:100]

    # ---------- 交互 ----------
    def fill(self, phone: str, password: str) -> bool:
        """预填账号密码；验证码仍需人工点"""
        try:
            self.page.fill("#username", phone)
            self.page.fill("#password", password)
            self.log("已填入账号密码，请在浏览器里完成图形验证码")
            return True
        except Exception as e:
            self.log(f"填入失败: {e}")
            return False

    def wait(self, timeout: float = 300) -> dict | None:
        """阻塞等待登录成功"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if self.result:
                    return self.result
            time.sleep(0.5)
        return None

    def screenshot(self, path: str) -> str | None:
        try:
            self.page.screenshot(path=path)
            return path
        except Exception:
            return None

    def close(self) -> None:
        for obj, meth in ((self._ctx, "close"), (self._browser, "close"), (self._pw, "stop")):
            try:
                if obj:
                    getattr(obj, meth)()
            except Exception:
                pass
        self._ctx = self._browser = self._pw = None
        self.page = None


# 全局单例：同一时刻只允许一个登录会话
_session: ChangyanSession | None = None
_session_lock = threading.Lock()


def start_session(headless: bool = False, mobile: bool = False,
                  phone: str = "", password: str = "") -> dict:
    global _session
    with _session_lock:
        if _session is not None:
            try:
                _session.close()
            except Exception:
                pass
            _session = None

        s = ChangyanSession(headless=headless, mobile=mobile)
        s.start()
        if phone and password:
            s.fill(phone, password)
        _session = s
        return {"ok": True, "logs": s.logs}


def session_status() -> dict:
    s = _session
    if s is None:
        return {"active": False}
    with s._lock:
        got = s.result is not None
    return {"active": True, "captured": got, "logs": s.logs[-30:]}


def poll_session() -> dict:
    """取当前会话的结果（如果有）"""
    s = _session
    if s is None:
        return {"active": False}
    with s._lock:
        if s.result:
            return {"ok": True, "uid": s.result["uid"],
                    "captchaResult": s.result["captchaResult"]}
    return {"ok": False, "active": True, "logs": s.logs[-10:]}


def close_session() -> dict:
    global _session
    with _session_lock:
        if _session:
            try:
                _session.close()
            except Exception:
                pass
            _session = None
    return {"ok": True}
