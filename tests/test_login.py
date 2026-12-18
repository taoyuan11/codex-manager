"""Drive the automation protocol without a real account or network access."""

import json
from unittest.mock import MagicMock

import pytest
import win32file
import win32pipe

from codex_manager import login
from codex_manager.api import Login
from codex_manager.browser_pipe import BrowserPipe
from codex_manager.login import AUTH_ORIGIN, MESSAGES, LoginAssistant

SCOPES = "openid+email+profile+offline_access"
PAGE = {
    "type": "page",
    "targetId": "initial",
    "browserContextId": "private",
    "url": AUTH_ORIGIN + "/log-in",
}


def make_assistant(query="scope=" + SCOPES):
    events = []
    pipe = MagicMock()
    session = Login("sample", AUTH_ORIGIN + "/oauth/authorize?" + query, False)
    assistant = LoginAssistant(pipe, "alias+cm@example.test", session, events.append)
    assistant.advance()
    pipe.send.assert_called_once_with("Target.getBrowserContexts", {}, None)
    respond(assistant, {"defaultBrowserContextId": "default"})
    return assistant, pipe, events


def respond(assistant, result):
    assistant.pipe.receive.return_value = {"result": result}
    assistant.advance()


def attach(assistant):
    respond(assistant, {"targetInfos": [PAGE]})
    respond(assistant, {"sessionId": "only-this-tab"})
    respond(assistant, {"targetInfo": PAGE})


def test_uses_only_one_private_auth_tab_and_pauses_on_redirect(monkeypatch):
    assistant, pipe, events = make_assistant()
    for unrelated in [
        {"url": AUTH_ORIGIN + ".example.test/log-in"},
        {"url": "http://auth.openai.com/log-in"},
        {"type": "iframe"},
        {"openerId": "popup"},
        {"browserContextId": "default"},
        {"browserContextId": ""},
    ]:
        respond(assistant, {"targetInfos": [PAGE | unrelated]})
        assert pipe.send.call_args.args[0] == "Target.getTargets"
    respond(assistant, {"targetInfos": [PAGE, PAGE | {"targetId": "other"}]})
    assert pipe.send.call_args.args[0] == "Target.getTargets"
    respond(assistant, {"targetInfos": [PAGE]})
    pipe.send.assert_called_with(
        "Target.attachToTarget", {"targetId": "initial", "flatten": True}, None
    )
    respond(assistant, {"sessionId": "only-this-tab"})
    monkeypatch.setattr(login.time, "monotonic", lambda: assistant.sent_at + 6)
    respond(assistant, {"targetInfo": PAGE | {"url": "https://other.test/"}})
    assert events == [MESSAGES["manual"]]
    pipe.send.assert_called_with("Target.getTargetInfo", {"targetId": "initial"}, None)
    respond(assistant, {"targetInfo": PAGE})
    method, params, session = pipe.send.call_args.args
    assert method == "Runtime.evaluate" and session == "only-this-tab"
    assert "alias+cm@example.test" in params["expression"]
    assert params["returnByValue"] is True


@pytest.mark.parametrize(
    "query, auto",
    [
        ("scope=" + SCOPES, True),
        ("scope=profile+openid+offline_access+email", True),
        ("scope=" + SCOPES + "+extra", False),
        ("scope=" + SCOPES + "&scope=other", False),
        ("", False),
    ],
)
def test_consent_limited_to_standard_scopes(query, auto):
    assistant, pipe, _ = make_assistant(query)
    attach(assistant)
    args = json.loads(pipe.send.call_args.args[1]["expression"].rsplit(")(", 1)[1][:-1])
    assert args == [AUTH_ORIGIN, assistant.email, [], auto, "", ""]


def test_credentials_are_passed_for_filling_and_cleared_after_submission(monkeypatch):
    pipe = MagicMock()
    session = Login("sample", AUTH_ORIGIN + "/oauth/authorize?scope=" + SCOPES, False)
    events = []
    assistant = LoginAssistant(
        pipe,
        "alias+cm@example.test",
        session,
        events.append,
        password="synthetic-pass word",
        totp="JBSWY3DPEHPK3PXP",
    )
    monkeypatch.setattr(login, "totp_code", lambda value: "246810")
    assistant.advance()
    respond(assistant, {"defaultBrowserContextId": "default"})
    attach(assistant)
    args = json.loads(pipe.send.call_args.args[1]["expression"].rsplit(")(", 1)[1][:-1])
    assert args[4:] == ["synthetic-pass word", "246810"]

    respond(assistant, {"result": {"value": "password_submitted"}})
    respond(assistant, {"targetInfo": PAGE})
    assert assistant.password == "" and assistant.totp == "JBSWY3DPEHPK3PXP"
    assert assistant.done == {"password_submitted"}
    args = json.loads(pipe.send.call_args.args[1]["expression"].rsplit(")(", 1)[1][:-1])
    assert args[3:] == [True, "", "246810"]

    respond(assistant, {"result": {"value": "totp_option"}})
    respond(assistant, {"targetInfo": PAGE})
    assert assistant.totp == "JBSWY3DPEHPK3PXP"
    assert "totp_option" in assistant.done

    respond(assistant, {"result": {"value": "code_submitted"}})
    respond(assistant, {"targetInfo": PAGE})
    assert assistant.password == "" and assistant.totp == ""
    args = json.loads(pipe.send.call_args.args[1]["expression"].rsplit(")(", 1)[1][:-1])
    assert args[3:] == [True, "", ""]
    assert assistant.done == {"password_submitted", "totp_option", "code_submitted"}
    assert "synthetic-pass word" not in repr(events) and "246810" not in repr(events)


def test_malformed_stored_totp_falls_back_to_manual_verification(monkeypatch):
    pipe = MagicMock()
    session = Login("sample", AUTH_ORIGIN + "/oauth/authorize?scope=" + SCOPES, False)
    assistant = LoginAssistant(
        pipe,
        "alias+cm@example.test",
        session,
        lambda _: None,
        totp="not-valid",
    )

    def invalid(value):
        raise ValueError("synthetic")

    monkeypatch.setattr(login, "totp_code", invalid)
    assistant.advance()
    respond(assistant, {"defaultBrowserContextId": "default"})
    attach(assistant)
    args = json.loads(pipe.send.call_args.args[1]["expression"].rsplit(")(", 1)[1][:-1])
    assert args[4:] == ["", ""]


def test_step_remembered_across_redirects_and_messages_not_repeated():
    assistant, pipe, events = make_assistant()
    attach(assistant)
    for step in ("filled", "submitted", "password", "password", "verification", "consent"):
        respond(assistant, {"result": {"value": step}})
        respond(assistant, {"targetInfo": PAGE})
    assert events == [
        MESSAGES[s] for s in ("filled", "submitted", "password", "verification", "consent")
    ]
    assert assistant.done == {"filled", "submitted", "consent"}
    assert json.dumps(sorted(assistant.done)) in pipe.send.call_args.args[1]["expression"]


@pytest.mark.parametrize("failure", ["timeout", "closed", "no_context", "no_script"])
def test_automation_errors_leave_callback_and_browser_available(monkeypatch, failure):
    assistant, pipe, events = make_assistant()
    if failure == "closed":
        pipe.receive.side_effect = BrokenPipeError("sensitive detail")
    elif failure == "timeout":
        pipe.receive.return_value = None
        monkeypatch.setattr(login.time, "monotonic", lambda: assistant.sent_at + 6)
    elif failure == "no_script":
        monkeypatch.setattr(login.Path, "read_text", MagicMock(side_effect=FileNotFoundError))
        attach(assistant)
    else:
        pipe.receive.return_value = {"error": {"message": "sensitive detail"}}
    assistant.advance()
    assistant.advance()
    pipe.close.assert_not_called()
    assert events == [MESSAGES["unavailable"]]


def test_pipe_reads_partial_replies_and_ignores_events():
    pipe = BrowserPipe()
    pipe.reader, pipe.writer = win32pipe.CreatePipe(None, 65536)
    try:
        pipe.send("Target.getTargets", {})
        assert pipe.receive()["method"] == "Target.getTargets"
        win32file.WriteFile(pipe.writer, b'{"method":"event"}\0{"id":0}\0{"i')
        assert pipe.receive() is None
        win32file.WriteFile(pipe.writer, b'd":1,"result":{}}\0')
        assert pipe.receive() == {"id": 1, "result": {}}
        assert pipe.receive() is None
    finally:
        pipe.close()
