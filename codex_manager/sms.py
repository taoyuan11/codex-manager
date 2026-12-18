"""Read-only provider account checks. Never display a URL, key or upstream error body."""

import json
import re
from enum import Enum
from urllib.parse import urlencode

from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkRequest

from .api import Problem

MAX_RESPONSE = 32 * 1024


class Channel(Enum):
    HERO = "Hero-SMS"
    OTPGO = "OTPGo"

    @property
    def credential(self):
        return "API Key" if self is Channel.HERO else "卡密"

    @property
    def docs(self):
        return "https://hero-sms.com/api" if self is Channel.HERO else "https://otpgo.top/#api-phone"

    def validate(self, raw: str) -> str:
        key = raw.strip()
        if not re.fullmatch(r"[!-~]{1,1280}", key):
            raise Problem(f"请输入有效的 {self.value} {self.credential}，无需添加前缀。")
        return key

    def balance_request(self, raw: str) -> QNetworkRequest:
        key = self.validate(raw)
        if self is Channel.HERO:
            # The SMS-Activate compatible balance method requires a query parameter.
            query = urlencode({"action": "getBalance", "api_key": key})
            request = QNetworkRequest(QUrl("https://hero-sms.com/stubs/handler_api.php?" + query))
        else:
            request = QNetworkRequest(QUrl("https://otpgo.top/v1/card-key/info"))
            request.setRawHeader(b"X-Card-Key", key.encode("ascii"))
        attr = QNetworkRequest.Attribute
        request.setAttribute(
            attr.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
        )
        request.setAttribute(attr.CacheSaveControlAttribute, False)
        request.setAttribute(attr.CookieLoadControlAttribute, QNetworkRequest.LoadControl.Manual)
        request.setAttribute(attr.CookieSaveControlAttribute, QNetworkRequest.LoadControl.Manual)
        request.setTransferTimeout(10_000)
        return request

    def balance(self, status: int, body: bytes) -> str:
        if status == 429:
            raise Problem("查询过于频繁，请稍后重试。")
        if status == 403 and self is Channel.OTPGO:
            raise Problem("访问被拒绝，请检查卡密是否已开通开放 API。")
        if status in (401, 403, 422):
            raise Problem(f"请检查 {self.credential} 和渠道访问权限。")
        if status != 200:
            raise Problem(f"渠道请求失败（HTTP {status}），请稍后重试。")
        if len(body) > MAX_RESPONSE:
            raise Problem("渠道响应过大，请稍后重试。")
        if self is Channel.HERO:
            data = body.strip()
            if data == b"BAD_KEY":
                raise Problem("API Key 无效，请重新输入。")
            if data == b"BANNED" or data.startswith(b"BANNED:"):
                raise Problem("渠道账户已受限，请联系平台。")
            if not data.startswith(b"ACCESS_BALANCE:"):
                raise Problem("无法识别 Hero-SMS 余额响应。")
            amount = data.removeprefix(b"ACCESS_BALANCE:").strip().decode("ascii", "replace")
            return _amount(amount)
        try:
            result = json.loads(body, parse_float=str)
        except (ValueError, RecursionError):
            raise Problem("无法识别 OTPGo 余额响应。") from None
        if not isinstance(result, dict) or result.get("success") is not True:
            raise Problem("查询失败，请检查卡密和开放 API 权限。")
        info = result.get("data")
        if not isinstance(info, dict):
            raise Problem("无法识别 OTPGo 卡密信息。")
        if info.get("allowApi") is False:
            raise Problem("此卡密未开通开放 API。")
        if info.get("status", "ACTIVE") != "ACTIVE":
            raise Problem("卡密不可用，请检查状态和有效期。")
        return "$" + _amount(info.get("availableCount"))


def _amount(value) -> str:
    # Only the numeric amount may leave the parser. Card info can echo the entire key.
    if not isinstance(value, (int, str)) or not re.fullmatch(
        r"-?\d{1,15}(?:\.\d{1,12})?", str(value), re.ASCII
    ):
        raise Problem("渠道返回的余额格式无效。")
    return str(value)
