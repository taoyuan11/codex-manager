"""Advance a single private OAuth tab while the loopback listener stays responsive."""

import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pywintypes

from .api import Login
from .browser_pipe import BrowserPipe
from .credentials import totp_code

AUTH_ORIGIN = "https://auth.openai.com"
STANDARD_SCOPES = {"openid", "profile", "email", "offline_access"}
MESSAGES = {
    "email_option": "已选择使用邮箱登录",
    "account": "已选择匹配的账号，正在继续",
    "filled": "已填写所选邮箱",
    "submitted": "已提交邮箱，正在等待下一步",
    "consent": "已核对邮箱并确认 Codex 授权",
    "password": "请在无痕窗口输入密码，完成后将自动继续",
    "password_submitted": "已填写密码并提交，正在等待下一步",
    "verification": "请在无痕窗口完成验证，随后将自动继续",
    "totp_option": "已选择验证器应用，正在继续",
    "code_submitted": "已填写 2FA 验证码并提交，正在等待下一步",
    "different": "页面邮箱与所选账号不符，请在无痕窗口核对",
    "manual": "请在无痕窗口处理当前步骤，识别到下一步后将自动继续",
    "unavailable": "无法自动操作，请在当前无痕窗口完成授权，CM 会自动接收结果",
}
ACTIONS = {
    "email_option",
    "account",
    "filled",
    "submitted",
    "consent",
    "password_submitted",
    "totp_option",
    "code_submitted",
}


class LoginAssistant:
    def __init__(
        self,
        pipe: BrowserPipe | None,
        email: str,
        login: Login,
        progress,
        *,
        password: str = "",
        totp: str = "",
    ):
        self.pipe = pipe
        self.email = email
        self.progress = progress
        self.password = password
        self.totp = totp
        scopes = parse_qs(urlsplit(login.url).query, keep_blank_values=True).get("scope", [])
        self.consent = len(scopes) == 1 and set(scopes[0].split()) == STANDARD_SCOPES
        self.done = set()
        self.default_context = self.target = self.session = None
        self.on_auth_page = False
        self.pending = ""
        self.last_status = ""
        self.waiting_since = time.monotonic()
        self.script = ""

    def _report(self, status):
        if status == "waiting":
            if time.monotonic() - self.waiting_since < 4:
                return
            status = "manual"
        else:
            self.waiting_since = time.monotonic()
        if status in ACTIONS:
            self.done.add(status)
            # Do not keep handing a secret to the page after its step has been submitted.
            if status == "password_submitted":
                self.password = ""
            elif status == "code_submitted":
                self.totp = ""
        if status != self.last_status:
            self.progress(MESSAGES[status])
            self.last_status = status

    def advance(self):
        """Poll at most one response per tick. Never fail OAuth on a browser automation error."""
        if self.pipe is None:
            self._report("unavailable")
            return
        try:
            if self.pending:
                response = self.pipe.receive()
                if response is None:
                    if time.monotonic() - self.sent_at > 5:
                        raise TimeoutError
                    return
                self._handle(response)
                self.pending = ""
            self._send_next()
        except (OSError, pywintypes.error, ValueError, KeyError, TypeError, AttributeError):
            # Keep the pipe alive until Browser.close(). Disconnecting can close Chromium.
            self.pipe = None
            self._report("unavailable")

    def _send_next(self):
        if not self.default_context:
            method, params = "Target.getBrowserContexts", {}
        elif not self.target:
            method, params = "Target.getTargets", {}
        elif not self.session:
            method, params = "Target.attachToTarget", {"targetId": self.target, "flatten": True}
        elif not self.on_auth_page:
            method, params = "Target.getTargetInfo", {"targetId": self.target}
        else:
            if not self.script:
                self.script = Path(__file__).with_name("login.js").read_text(encoding="utf-8")
            otp = ""
            if self.totp and "code_submitted" not in self.done:
                try:
                    otp = totp_code(self.totp)
                except (TypeError, ValueError):
                    # A malformed stored secret falls back to completing this step manually.
                    otp = ""
            args = json.dumps([
                AUTH_ORIGIN,
                self.email,
                sorted(self.done),
                self.consent,
                self.password,
                otp,
            ])
            method = "Runtime.evaluate"
            params = {"expression": f"({self.script})({args})", "returnByValue": True, "timeout": 1500}
            self.on_auth_page = False
        self.pipe.send(method, params, self.session if method == "Runtime.evaluate" else None)
        self.pending = method
        self.sent_at = time.monotonic()

    def _handle(self, response):
        if self.pending == "Runtime.evaluate":
            # Cross-document redirects can destroy the JavaScript context mid-request.
            result = response.get("result", {}).get("result", {})
            self._report(result.get("value", "waiting"))
            return
        result = response["result"]
        if self.pending == "Target.getBrowserContexts":
            self.default_context = result["defaultBrowserContextId"]
        elif self.pending == "Target.getTargets":
            pages = [
                item
                for item in result["targetInfos"]
                if item["type"] == "page"
                and not item.get("openerId")
                and item.get("browserContextId")
                and item["browserContextId"] != self.default_context
                and item["url"].startswith(AUTH_ORIGIN + "/")
            ]
            if len(pages) == 1:
                self.target = pages[0]["targetId"]
            else:
                self._report("waiting")
        elif self.pending == "Target.attachToTarget":
            self.session = result["sessionId"]
        elif self.pending == "Target.getTargetInfo":
            # Recheck the tab after every step. The script checks location again
            # in case of a navigation between the two commands.
            page = result["targetInfo"]
            self.on_auth_page = page["targetId"] == self.target and page["url"].startswith(
                AUTH_ORIGIN + "/"
            )
            if not self.on_auth_page:
                self._report("waiting")
