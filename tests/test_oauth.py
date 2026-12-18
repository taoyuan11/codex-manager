import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.client import HTTPConnection
from threading import Event
from unittest.mock import MagicMock

import pytest

from codex_manager import oauth
from codex_manager.api import CPAMP, Login, Outcome, Problem
from codex_manager.directory import Account, Credential
from codex_manager.oauth import Cancelled, Loopback, authorize, verify_result

ACCOUNT = Account(1, "a@site.test", "", "", "", "", "new", "", "", "")
ROW = Credential("a@site.test", "1", "codex.json", "plus", "linked", "yesterday")


def test_loopback_local_only_and_replay():
    browser = MagicMock()
    cancel = Event()
    with Loopback(0) as listener, ThreadPoolExecutor(1) as executor:
        assert {s.server_address[0] for s in listener.servers} <= {"127.0.0.1", "::1"}
        port = listener.port
        with pytest.raises(Problem, match="端口"), Loopback(port):
            pytest.fail("should not share a port")

        def send(body, host="localhost"):
            conn = HTTPConnection("127.0.0.1", port, timeout=3)
            conn.request("GET", body, headers={"Host": f"{host}:{port}"})
            response = conn.getresponse()
            status, content = response.status, response.read()
            conn.close()
            assert b"fakecode" not in content
            return status

        result = executor.submit(listener.wait, "s", browser, cancel, time.monotonic() + 5)
        try:
            path = "/auth/callback?state=s&code=fakecode"
            assert send(path, "not-local.test") == 400
            assert send("/auth/callback?state=other&code=fakecode") == 400
            assert send(path + "&state=s") == 400
            assert send(path + "&error=no") == 400
            assert send("/wrong?state=s&code=fakecode") == 400
            assert send(path) == 200
            assert result.result(timeout=2) == "fakecode"
        finally:
            cancel.set()
    with Loopback(port):
        pass


def test_cancel_timeout_and_window_closed():
    stop = Event()
    browser = MagicMock()
    with Loopback(0) as listener:
        with pytest.raises(Problem, match="5 分钟"):
            listener.wait("a", browser, stop, 0)
        browser.running.return_value = False
        with pytest.raises(Cancelled, match="关闭"):
            listener.wait("a", browser, stop, time.monotonic() + 5)
        stop.set()
        with pytest.raises(Cancelled, match="取消"):
            listener.wait("a", browser, stop, time.monotonic() + 5)


def test_outcome_requires_matching_identity():
    assert verify_result(ACCOUNT, [], [ROW], Outcome("1", True), None) == ROW
    assert verify_result(ACCOUNT, [], [ROW], Outcome("1", False), None).state == "saved"
    assert verify_result(ACCOUNT, [], [ROW], Outcome("", None), None) == ROW
    changed = replace(ROW, modified="today")
    assert verify_result(ACCOUNT, [ROW], [changed], Outcome("", None), ROW) == changed
    invalid = (replace(ROW, id="2"), replace(ROW, email="different@site.test"))
    for records, outcome in (
        ([], Outcome("1", True)),
        ([ROW], Outcome("", None)),
        ([invalid[0]], Outcome("2", True)),
        ([invalid[1]], Outcome("1", True)),
    ):
        with pytest.raises(Problem, match="无法确认"):
            verify_result(ACCOUNT, [ROW], records, outcome, ROW)


@pytest.fixture
def simulated(monkeypatch):
    api = MagicMock(version="v8")
    api.detect.return_value = []
    api.start.return_value = Login("s", "https://example.test", True)
    api.status.return_value = Outcome("1", True)
    api.list_credentials.return_value = [ROW]
    api.cancel.return_value = True
    browser, local = MagicMock(), MagicMock()
    local.return_value.__enter__.return_value.wait.return_value = "code-marker"
    monkeypatch.setattr(oauth, "Browser", browser)
    monkeypatch.setattr(oauth, "Loopback", local)
    return api, browser, local


def test_authorize(simulated):
    api, browser, local = simulated
    progress = MagicMock()
    result = authorize(api, ACCOUNT, "Edge", Event(), progress)
    browser.assert_called_once_with("Edge", api.start.return_value.url, automate=True)
    assert "无痕" in str(progress.call_args_list) and "误登录" not in str(progress.call_args_list)
    advance = local.return_value.__enter__.return_value.wait.call_args.args[-1]
    assert advance.__self__.email == ACCOUNT.email
    assert advance.__self__.pipe is browser.return_value.__enter__.return_value.pipe
    api.start.assert_called_once_with(ACCOUNT.email, None)
    api.callback.assert_called_once_with("s", "code-marker")
    api.status.assert_called_once_with("s")
    api.cancel.assert_not_called()
    assert result == ROW
    browser.return_value.__exit__.assert_called_once()
    local.return_value.__exit__.assert_called_once()


def test_authorize_gives_imported_credentials_only_to_the_login_assistant(simulated):
    api, _, local = simulated
    progress = MagicMock()
    authorize(
        api,
        ACCOUNT,
        "Edge",
        Event(),
        progress,
        "synthetic-password",
        "JBSWY3DPEHPK3PXP",
    )
    assistant = local.return_value.__enter__.return_value.wait.call_args.args[-1].__self__
    assert assistant.password == "synthetic-password"
    assert assistant.totp == "JBSWY3DPEHPK3PXP"
    assert "synthetic-password" not in str(progress.call_args_list)
    assert "JBSWY3DPEHPK3PXP" not in str(progress.call_args_list)


def test_cancelled_during_start_before_browser(simulated):
    api, browser, local = simulated
    stop = Event()

    def start(*args):
        stop.set()
        return Login("s", "https://example.test", False)

    api.start.side_effect = start
    with pytest.raises(Cancelled):
        authorize(api, ACCOUNT, "Edge", stop, MagicMock())
    browser.assert_not_called()
    api.cancel.assert_called_once_with("s")
    api.callback.assert_not_called()
    local.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("wrong", ["email", "target", "none"])
def test_cpamp_reauthorization_checks_remote_identity(simulated, wrong):
    api, browser, _ = simulated
    api.version = CPAMP
    api.detect.return_value = [ROW]
    api.start.return_value = Login("s", "https://example.test", False)
    account = replace(ACCOUNT, remote_id=ROW.id)

    progress = MagicMock()

    if wrong == "none":
        assert authorize(api, account, "Edge", Event(), progress) == ROW
    else:
        updated = replace(ROW, email="wrong@site.test") if wrong == "email" else replace(ROW, id="2")
        api.list_credentials.return_value = [updated]
        api.status.return_value = Outcome(updated.id, True)
        with pytest.raises(Problem, match="未建立新关联"):
            authorize(api, account, "Edge", Event(), progress)
    assert "服务端可能保存误登录的账号" in str(progress.call_args_list)
    browser.assert_called_once_with("Edge", api.start.return_value.url, automate=True)
    browser.return_value.__exit__.assert_called_once()


def test_wait_failure_cleans_both(simulated):
    api, browser, local = simulated
    local.return_value.__enter__.return_value.wait.side_effect = Problem("timeout")
    with pytest.raises(Problem, match="timeout"):
        authorize(api, ACCOUNT, "Edge", Event(), MagicMock())
    browser.return_value.__exit__.assert_called_once()
    local.return_value.__exit__.assert_called_once()
    api.cancel.assert_called_once_with("s")


def test_ambiguous_requires_selection(simulated):
    api, browser, _ = simulated
    api.detect.return_value = [ROW, replace(ROW, id="2")]
    with pytest.raises(Problem, match="选择关联"):
        authorize(api, ACCOUNT, "Edge", Event(), MagicMock())
    browser.assert_not_called()
    api.start.assert_not_called()
