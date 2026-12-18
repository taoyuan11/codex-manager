"""One interactive OAuth flow at a time, with a short-lived loopback listener."""

import errno
import socket
import time
from contextlib import ExitStack
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from select import select
from threading import Event
from urllib.parse import parse_qs, urlsplit

from .api import CPA, BlockingProblem, Outcome, Problem
from .directory import Account, Credential, email_key, group_remote, match
from .login import LoginAssistant
from .windows import Browser


class Cancelled(Problem):
    pass


class _CallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        listener = self.server.listener
        try:
            parsed = urlsplit(self.path)
            params = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=24)
        except ValueError:
            self.send_error(400)
            return
        ok = (
            self.headers.get_all("Host") == [f"localhost:{listener.port}"]
            and not parsed.scheme
            and not parsed.netloc
            and parsed.path == "/auth/callback"
            and listener.state
            and params.get("state") == [listener.state]
            and listener.result is None
        )
        code, error = params.get("code", []), params.get("error", [])
        if not ok or len(code) + len(error) != 1 or not (code or error)[0].strip():
            self.send_error(400)
            return
        listener.result = code[0] if code else ""
        message = (
            "已收到授权结果，请返回 Codex Manager 查看。" if code else "授权未完成，可返回应用重试。"
        )
        body = (
            "<!doctype html><meta charset=utf-8><title>Codex Manager</title>"
            "<h2>Codex Manager</h2><p>" + message + "</p>"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server(HTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        super().server_bind()

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(1.0)
        return conn, addr

    def handle_error(self, request, client_address):
        # The browser may close while receiving the static response.
        pass


class _Server6(_Server):
    address_family = socket.AF_INET6


class Loopback:
    def __init__(self, port=1455):
        self.port = port
        self.servers = []
        self.result = None
        self.state = ""

    def __enter__(self):
        for cls, host in ((_Server, "127.0.0.1"), (_Server6, "::1")):
            try:
                server = cls((host, self.port), _CallbackHandler)
            except OSError as exc:
                if exc.errno in {errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL, 10047, 10049}:
                    continue
                self.close()
                raise BlockingProblem(
                    f"本机回调端口 {self.port} 被占用或不可用，请关闭其他授权任务。"
                ) from None
            self.port = server.server_port
            server.listener = self
            self.servers.append(server)
        if not self.servers:
            raise BlockingProblem("本机回环接口不可用。")
        return self

    def wait(self, state, browser, cancel: Event, deadline: float, advance=None):
        self.state = state
        while self.result is None:
            if cancel.is_set():
                raise Cancelled("已取消授权。")
            if time.monotonic() >= deadline:
                raise Problem("授权等待超过 5 分钟，请重新发起。")
            ready, _, _ = select(self.servers, [], [], 0.2)
            if ready:
                ready[0].handle_request()
            elif not browser.running():
                raise Cancelled("授权窗口已关闭。")
            elif advance and not cancel.is_set() and time.monotonic() < deadline:
                advance()
        if not self.result:
            raise Cancelled("浏览器中的授权被拒绝。")
        return self.result

    def close(self):
        for server in self.servers:
            server.server_close()
        self.servers.clear()
        self.state = ""
        self.result = None

    def __exit__(self, *_):
        self.close()


def verify_result(
    account: Account,
    old: list[Credential],
    new: list[Credential],
    outcome: Outcome,
    target: Credential | None,
) -> Credential:
    """Require evidence for this login. An existing row alone cannot prove success."""
    rows = group_remote(new).get(email_key(account.email), [])
    if outcome.auth_id:
        candidates = [r for r in rows if r.id == outcome.auth_id]
    else:
        before = {r.id: r.modified for r in old}
        candidates = [
            r for r in rows if r.id not in before or (r.modified and before[r.id] != r.modified)
        ]
    if len(candidates) != 1 or (target and candidates[0].id != target.id):
        raise Problem("无法确认保存的邮箱和记录与所选账号一致，未建立新关联。请检查远程记录并同步。")
    result = candidates[0]
    if outcome.adopted is False:
        result = replace(result, state="saved")
    return result


def authorize(
    api: CPA,
    account: Account,
    choice: str,
    cancel: Event,
    progress,
    password: str = "",
    totp: str = "",
) -> Credential:
    progress("正在核对远程记录")
    before = api.detect()
    rows = group_remote(before).get(email_key(account.email), [])
    target, state = match(rows, account.remote_id)
    if state == "choose":
        raise Problem("该邮箱有多条或已变化的远程记录，请先在账号管理中选择关联。")
    if cancel.is_set():
        raise Cancelled("已取消授权。")
    # Reserve the registered redirect before creating a remote session.
    with ExitStack() as stack:
        listener = stack.enter_context(Loopback())
        deadline = time.monotonic() + 300
        login = api.start(account.email, target)
        sent = completed = False
        try:
            if cancel.is_set():
                raise Cancelled("已取消授权。")
            if time.monotonic() >= deadline:
                raise Problem("会话已过期，请重新授权。")

            def browser_progress(message):
                if not login.guarded:
                    message += "（服务端可能保存误登录的账号）"
                progress(message)

            browser_progress("正在打开无痕窗口并自动授权")
            browser = stack.enter_context(Browser(choice, login.url, automate=True))
            assistant = LoginAssistant(
                browser.pipe,
                account.email,
                login,
                browser_progress,
                password=password,
                totp=totp,
            )
            code = listener.wait(login.state, browser, cancel, deadline, assistant.advance)
            listener.close()
            if cancel.is_set():
                raise Cancelled("已取消授权。")
            progress("正在等待服务器保存授权")
            sent = True
            api.callback(login.state, code)
            del code
            while True:
                if cancel.is_set():
                    raise Cancelled("已停止等待，服务器可能已保存授权，请同步状态。")
                if time.monotonic() >= deadline:
                    raise Problem("等待服务器确认超时，请同步状态。")
                outcome = api.status(login.state)
                if outcome is not None:
                    completed = True
                    break
                cancel.wait(1.25)
            progress("正在核对授权邮箱与记录")
            return verify_result(account, before, api.list_credentials(), outcome, target)
        except Cancelled as exc:
            if not completed and not api.cancel(login.state) and not sent:
                raise Cancelled("已关闭本地授权，未确认远程取消，待处理会话将超时。") from exc
            raise
        except Exception:
            if not completed:
                api.cancel(login.state)
            raise
