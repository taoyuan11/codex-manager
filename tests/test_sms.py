from urllib.parse import parse_qs

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkRequest

from codex_manager.api import Problem
from codex_manager.sms import MAX_RESPONSE, Channel


def test_balance_requests_are_provider_scoped():
    hero = Channel.HERO.balance_request(" sample+/%&=|@#? ")
    assert hero.url().toString().split("?")[0] == "https://hero-sms.com/stubs/handler_api.php"
    assert parse_qs(hero.url().query(QUrl.FullyEncoded)) == {
        "action": ["getBalance"],
        "api_key": ["sample+/%&=|@#?"],
    }
    assert not hero.hasRawHeader("X-Card-Key")
    otp = Channel.OTPGO.balance_request(" test-card ")
    assert otp.url().toString() == "https://otpgo.top/v1/card-key/info"
    assert bytes(otp.rawHeader("X-Card-Key")) == b"test-card"
    for req in (hero, otp):
        attr = QNetworkRequest.Attribute
        assert (
            req.attribute(attr.RedirectPolicyAttribute)
            == QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
        )
        assert req.attribute(attr.CacheSaveControlAttribute) is False
        assert req.attribute(attr.CookieSaveControlAttribute) == QNetworkRequest.LoadControl.Manual
        assert req.attribute(attr.CookieLoadControlAttribute) == QNetworkRequest.LoadControl.Manual
        assert 0 < req.transferTimeout() <= 15_000


@pytest.mark.parametrize("key", ["", "  ", "Bearer sample", "a\r\nb", "card\x00", "中", "a" * 1281])
def test_invalid_keys_are_rejected_before_request(key):
    for channel in Channel:
        with pytest.raises(Problem):
            channel.balance_request(key)


def test_provider_balance_success():
    assert Channel.HERO.balance(200, b"ACCESS_BALANCE:0") == "0"
    assert Channel.HERO.balance(200, b" ACCESS_BALANCE:2.3100\r\n") == "2.3100"
    card = (
        b'{"success":true,"data":{"code":"secret","totalCount":10,"usedCount":1.5,'
        b'"frozenCount":0.25,"availableCount":8.25,"status":"ACTIVE","allowApi":true}}'
    )
    assert Channel.OTPGO.balance(200, card) == "$8.25"
    assert Channel.OTPGO.balance(200, b'{"success":true,"data":{"availableCount":0}}') == "$0"


@pytest.mark.parametrize(
    "channel, status, body, detail",
    [
        (Channel.HERO, 200, b"BAD_KEY", "API Key"),
        (Channel.HERO, 200, b"BANNED:secret", "受限"),
        (Channel.HERO, 200, b"ACCESS_BALANCE:23\nsecret", "格式"),
        (Channel.HERO, 200, b"<html>secret</html>", "识别"),
        (Channel.HERO, 422, b"secret", "API Key"),
        (Channel.OTPGO, 401, b"secret", "卡密"),
        (Channel.OTPGO, 403, b"secret", "开放 API"),
        (Channel.OTPGO, 200, b'{"success":true,"data":{"allowApi":false}}', "开放 API"),
        (Channel.OTPGO, 200, b'{"success":true,"data":{"status":"EXPIRED"}}', "有效期"),
        (Channel.OTPGO, 200, b'{"success":true,"data":{"availableCount":true}}', "格式"),
        (Channel.OTPGO, 200, b'{"success":true,"data":{"availableCount":"secret"}}', "格式"),
        (Channel.OTPGO, 200, b'{"success":false,"error":{"message":"secret"}}', "权限"),
        (Channel.OTPGO, 200, b"not-json-secret", "识别"),
        (Channel.OTPGO, 200, b" " * (MAX_RESPONSE + 1), "过大"),
        (Channel.OTPGO, 302, b"secret", "302"),
        (Channel.HERO, 429, b"secret", "频繁"),
        (Channel.HERO, 500, b"secret", "500"),
    ],
)
def test_response_errors_never_include_remote_text(channel, status, body, detail):
    with pytest.raises(Problem, match=detail) as error:
        channel.balance(status, body)
    assert "secret" not in str(error.value)
