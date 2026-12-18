"""Optional local-only browser smoke tests, plus Windows credential store checks."""

import json
import os
import time
from contextlib import contextmanager
from threading import Event
from typing import ClassVar
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import pywintypes
import win32api
import win32con
import win32event
import win32job
import win32process

from codex_manager import login, oauth
from codex_manager.api import Login
from codex_manager.browser_pipe import BrowserPipe
from codex_manager.credentials import totp_code
from codex_manager.oauth import Loopback
from codex_manager.windows import Browser, read_key, store_key


def test_windows_key_roundtrip():
    endpoint = f"https://{uuid4().hex}.invalid"
    assert not read_key(endpoint)
    try:
        store_key(endpoint, "local-test-only")
        assert read_key(endpoint) == "local-test-only"
        assert not read_key(endpoint + "/other")
        assert not read_key(endpoint, namespace="SMS")
        store_key(endpoint, "local-test-channel", namespace="SMS")
        assert read_key(endpoint, namespace="SMS") == "local-test-channel"
        assert read_key(endpoint) == "local-test-only"
    finally:
        store_key(endpoint, "")
        store_key(endpoint, "", namespace="SMS")
    assert not read_key(endpoint)
    assert not read_key(endpoint, namespace="SMS")


@contextmanager
def owned_browser(name, url):
    handles = []
    with Browser(name, url, automate=True) as browser:
        print(
            "Owned browser, stop with Browser.close()",
            browser.pid,
            browser.created,
            browser.exe,
            flush=True,
        )
        directory = browser.profile
        assert directory.is_dir()
        try:
            yield browser
        finally:
            for pid in win32job.QueryInformationJobObject(
                browser.job, win32job.JobObjectBasicProcessIdList
            ):
                try:
                    handle = win32api.OpenProcess(
                        win32con.SYNCHRONIZE
                        | win32con.PROCESS_QUERY_INFORMATION
                        | win32con.PROCESS_VM_READ,
                        False,
                        pid,
                    )
                except pywintypes.error:
                    continue
                handles.append(handle)
                try:
                    print(
                        "Owned job member",
                        pid,
                        win32process.GetProcessTimes(handle)["CreationTime"],
                        win32process.GetModuleFileNameEx(handle, 0),
                        flush=True,
                    )
                except pywintypes.error:
                    pass
    assert handles
    assert not directory.exists()
    for handle in handles:
        assert win32event.WaitForSingleObject(handle, 2500) == win32event.WAIT_OBJECT_0
        handle.Close()
    print("Verified browser exit and profile cleanup:", name, flush=True)


@pytest.mark.skipif(not os.getenv("CODEX_MANAGER_BROWSER_TEST"), reason="opt-in visible browser test")
@pytest.mark.parametrize("name", ["Edge", "Chrome"])
def test_real_browser(name, monkeypatch):
    def no_pipe(*_):
        raise OSError

    monkeypatch.setattr(BrowserPipe, "launch", no_pipe)
    with Loopback(0) as listener:
        url = f"http://localhost:{listener.port}/auth/callback?state=sample&code=local-only"
        with owned_browser(name, url) as browser:
            assert browser.pipe is None
            assert listener.wait("sample", browser, Event(), time.monotonic() + 15) == "local-only"


class _LocalPages(oauth._CallbackHandler):
    """Simulate the user's verification steps without entering any credentials."""

    pages: ClassVar[dict[str, str]] = {
        "/log-in": """
            <button onclick="fail()">Continue with Google</button>
            <form onsubmit="return nextStep(event)">
              <input type=email name=username required oninput="this.form.lastElementChild.disabled=false">
              <button disabled>继续</button>
            </form>
            <script>
              function nextStep(event) {
                event.preventDefault();
                if (document.querySelector('input').value !== 'test+cm@example.test') fail();
                else location.replace('/log-in/password');
              }
            </script>""",
        "/log-in/password": """
            <input type=password><button onclick="fail()">Continue</button>
            <script>setTimeout(() => location.replace('/email-verification'), 1350)</script>""",
        "/email-verification": """
            <input autocomplete=one-time-code><button onclick="fail()">Continue</button>
            <script>setTimeout(() => location.replace('/sign-in-with-chatgpt/codex/consent'), 1350)</script>""",
        "/sign-in-with-chatgpt/codex/consent": """
            <h1>Sign in to Codex with ChatGPT</h1><p>other@example.test</p>
            <button onclick="fail()">Cancel</button>
            <button id="ok" onclick="fail()">Continue</button>
            <script>
              setTimeout(() => {
                document.querySelector('p').textContent = 'TEST+cm@example.test';
                document.querySelector('#ok').onclick = () =>
                  location.replace('/auth/callback?state=sample&code=local-only');
              }, 1350);
            </script>""",
    }

    def do_GET(self):
        page = self.pages.get(urlsplit(self.path).path)
        if not page:
            return super().do_GET()
        content = (
            "<!doctype html><meta charset=utf-8><title>CM local test</title>"
            "<script>function fail(){location.replace('/auth/callback?state=sample&error=wrong')}</script>"
            + page
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


@pytest.mark.skipif(not os.getenv("CODEX_MANAGER_BROWSER_TEST"), reason="opt-in visible browser test")
@pytest.mark.parametrize("name", ["Edge", "Chrome"])
def test_real_private_flow(name, monkeypatch):
    monkeypatch.setattr(oauth, "_CallbackHandler", _LocalPages)
    with Loopback(0) as listener:
        origin = f"http://localhost:{listener.port}"
        monkeypatch.setattr(login, "AUTH_ORIGIN", origin)
        url = origin + "/log-in?scope=openid+profile+email+offline_access"
        session = Login("sample", url, True)
        events = []
        with owned_browser(name, url) as browser:
            assert browser.pipe is not None
            assistant = login.LoginAssistant(
                browser.pipe,
                "test+cm@example.test",
                session,
                events.append,
                totp=LOCAL_TOTP,
            )
            result = listener.wait("sample", browser, Event(), time.monotonic() + 18, assistant.advance)
            assert result == "local-only"
            # The callback may arrive before we poll the final button's click result.
            for step in ("filled", "submitted", "password", "verification", "different"):
                assert events.count(login.MESSAGES[step]) == 1, events
            # A stored authenticator secret must never be submitted on the email-code page.
            assert login.MESSAGES["code_submitted"] not in events


LOCAL_PASSWORD = "cm-local-synthetic-pass"
LOCAL_TOTP = "JBSWY3DPEHPK3PXP"


class _LocalCredentialPages(_LocalPages):
    """Local pages shaped like OpenAI's real password, MFA choice, TOTP, and consent steps."""

    pages: ClassVar[dict[str, str]] = {
        "/log-in": _LocalPages.pages["/log-in"],
        "/log-in/password": """
            <h1>Enter your password</h1>
            <form onsubmit="return nextStep(event)">
              <input type=text readonly value="test+cm@example.test" aria-label="Email">
              <input type=password name=password autocomplete="current-password webauthn" required>
              <button type=submit>Continue</button>
            </form>
            <script>
              function nextStep(event) {
                event.preventDefault();
                if (document.querySelector('input[type=password]').value !== 'cm-local-synthetic-pass') fail();
                else setTimeout(() => location.replace('/mfa-challenge'), 450);
                return false;
              }
            </script>""",
        "/mfa-challenge": """
            <h1>Select a method to verify your identity</h1>
            <a href="/mfa-challenge/factor-test">Authenticator app</a>
            <button onclick="fail()">Text message</button>""",
        "/mfa-challenge/factor-test": """
            <h1>Check your authenticator app</h1>
            <p>Enter the current 6-digit code for your account from your authenticator app.</p>
            <form onsubmit="return nextStep(event)">
              <input name=code type=text aria-describedby=hint maxlength=6 autocomplete=off
                oninput="const input=this, button=this.form.querySelector('button');
                  setTimeout(() => { button.disabled = input.value.length !== 6 }, 80)">
              <button type=submit disabled>Continue</button>
            </form>
            <script>
              const validCodes = __VALID_CODES__;
              function nextStep(event) {
                event.preventDefault();
                if (!validCodes.includes(document.querySelector('input[name=code]').value)) fail();
                else setTimeout(() => location.replace('/sign-in-with-chatgpt/codex/consent'), 350);
                return false;
              }
            </script>""",
        "/sign-in-with-chatgpt/codex/consent": _LocalPages.pages[
            "/sign-in-with-chatgpt/codex/consent"
        ],
    }

    def do_GET(self):
        path = urlsplit(self.path).path
        page = self.pages.get(path)
        if page and "__VALID_CODES__" in page:
            now = time.time()
            codes = [totp_code(LOCAL_TOTP, now + offset) for offset in (-30, 0, 30)]
            self.pages = dict(self.pages)
            self.pages[path] = page.replace("__VALID_CODES__", json.dumps(codes))
        return super().do_GET()


@pytest.mark.skipif(not os.getenv("CODEX_MANAGER_BROWSER_TEST"), reason="opt-in visible browser test")
@pytest.mark.parametrize("name", ["Edge", "Chrome"])
def test_real_private_flow_with_imported_credentials(name, monkeypatch):
    monkeypatch.setattr(oauth, "_CallbackHandler", _LocalCredentialPages)
    with Loopback(0) as listener:
        origin = f"http://localhost:{listener.port}"
        monkeypatch.setattr(login, "AUTH_ORIGIN", origin)
        url = origin + "/log-in?scope=openid+profile+email+offline_access"
        session = Login("sample", url, True)
        events = []
        with owned_browser(name, url) as browser:
            assert browser.pipe is not None
            assistant = login.LoginAssistant(
                browser.pipe,
                "test+cm@example.test",
                session,
                events.append,
                password=LOCAL_PASSWORD,
                totp=LOCAL_TOTP,
            )
            result = listener.wait(
                "sample", browser, Event(), time.monotonic() + 22, assistant.advance
            )
            assert result == "local-only"
            for step in (
                "filled",
                "submitted",
                "password_submitted",
                "totp_option",
                "code_submitted",
                "different",
            ):
                assert events.count(login.MESSAGES[step]) == 1, events
            assert events.count(login.MESSAGES["consent"]) <= 1
            assert assistant.password == "" and assistant.totp == ""
            assert login.MESSAGES["password"] not in events
            assert login.MESSAGES["verification"] not in events
