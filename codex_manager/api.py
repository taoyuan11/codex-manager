"""Minimal management client. Never surface upstream bodies or request URLs as errors."""

import json
import re
import time
from dataclasses import dataclass, field, replace
from ipaddress import ip_address, ip_network
from urllib.parse import parse_qs, urlsplit

import httpx

from .details import mapping, parse_details, parse_quota, plan_name
from .directory import Credential, email_key

REDIRECT = "http://localhost:1455/auth/callback"
CPAMP = "CPAMP v2"
CPAMP_BRIDGE = "/api/v2/cpamp"
LAN_NETWORKS = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))


class Problem(Exception):
    """An explicitly sanitized error safe for the UI."""


class BlockingProblem(Problem):
    """A shared prerequisite failed. Do not repeat the operation for other accounts."""


class Missing(BlockingProblem):
    pass


class QuotaProblem(Problem):
    """A problem with a single account. Other accounts can still be queried."""


def validate_key(key: str):
    if not key or not key.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise BlockingProblem("请输入有效的管理密钥，不要加 Bearer 前缀。")


def server_address(raw: str) -> str:
    raw = raw.strip().rstrip("/")
    try:
        url = urlsplit(raw)
        host = url.hostname
        port = url.port
    except ValueError:
        raise Problem("服务地址或端口无效。") from None
    if (
        url.scheme not in {"http", "https"}
        or not host
        or url.username is not None
        or url.query
        or url.fragment
        or port == 0
        or "\\" in raw
        or any(ch.isspace() or ord(ch) < 32 for ch in raw)
        or any(p in {".", ".."} for p in url.path.split("/"))
    ):
        raise Problem("请输入服务地址，可含路径前缀，请勿附带密钥或查询参数。")
    if url.scheme == "http" and host != "localhost":
        try:
            ip = ip_address(host)
        except ValueError:
            raise Problem("HTTP 请使用局域网 IP 地址，域名请使用 HTTPS。") from None
        if not ip.is_loopback and not any(ip in net for net in LAN_NETWORKS):
            raise Problem("仅允许局域网 IP 或本机使用 HTTP，外网请使用 HTTPS。")
    path = re.sub(r"/v[08]/management$|/management\.html$", "", url.path.rstrip("/"))
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    return f"{url.scheme}://{authority}{path}"


def cpamp_address(raw: str) -> str:
    """One stable bridge URL for the connection, bindings and Windows credential target."""
    address = server_address(raw)
    parts = urlsplit(address)
    path = parts.path
    for suffix in (CPAMP_BRIDGE, "/api/v2", "/ui"):
        if path.endswith(suffix):
            path = path.removesuffix(suffix)
            break
    if (
        not path
        or "//" in path
        or "%" in path
        or path.startswith("/.well-known/")
        or path.endswith(("/v1", "/v1beta", "/api/v2", CPAMP_BRIDGE))
    ):
        raise Problem("请粘贴带控制前缀的 CPAMP 控制台地址，请勿填写推理地址或认领链接。")
    return parts._replace(path=path + CPAMP_BRIDGE).geturl()


def service_name(version: str) -> str:
    return CPAMP if version == CPAMP else f"CPA {version}".strip()


def check_login_url(url: str, state: str):
    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True)
        if (
            parts.scheme == "https"
            and parts.netloc == "auth.openai.com"
            and parts.path == "/oauth/authorize"
            and not parts.fragment
            and query.get("redirect_uri") == [REDIRECT]
            and query.get("state") == [state]
            and query.get("response_type") == ["code"]
            and query.get("code_challenge_method") == ["S256"]
            and len(query.get("code_challenge", [])) == 1
            and query["code_challenge"][0]
            and query.get("client_id") == ["app_EMoamEEZ73f0CkXaXp7hrann"]
            and not any(ord(c) < 33 or c == "\\" for c in url)
        ):
            return
    except ValueError:
        pass
    raise BlockingProblem("授权链接校验失败，请检查 CPA 版本与回调配置。")


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_credentials(data: dict) -> list[Credential]:
    if not isinstance(data.get("files"), list):
        raise BlockingProblem("CPA 没有返回有效的账号列表，请检查服务地址。")
    entries = []
    for entry in data["files"]:
        if not isinstance(entry, dict):
            raise BlockingProblem("CPA 返回了无效的记录，已保留本地状态。")
        if _text(entry.get("provider") or entry.get("type")).lower() != "codex":
            continue
        if _text(entry.get("account_type")).lower() in {"api_key", "apikey"}:
            continue
        email = email_key(_text(entry.get("email")))
        name = _text(entry.get("name"))
        uid = _text(entry.get("id")) or name
        if not email or not uid:
            continue
        info = mapping(entry.get("id_token"))
        signals = mapping(mapping(entry.get("quota")).get("signals"))
        plan = plan_name(
            entry.get("plan_type"),
            info.get("plan_type"),
            signals.get("X-Codex-Plan-Type"),
            signals.get("x-codex-plan-type"),
        )
        status = _text(entry.get("status")).lower()
        if entry.get("disabled") or status == "disabled":
            state = "disabled"
        elif entry.get("requires_sign_in"):
            state = "expired"
        elif (
            entry.get("unavailable")
            or entry.get("quota_blocked")
            or status in {"error", "failed", "unavailable"}
        ):
            state = "error"
        elif entry.get("recovery_stage") == "credential_saved":
            state = "saved"
        elif status in {"ok", "active", "ready", "available", "enabled"}:
            state = "linked"
        else:
            state = "unknown"
        modified = _text(entry.get("updated_at")) or _text(entry.get("modtime"))
        entries.append(
            Credential(
                email,
                uid,
                name or uid,
                plan,
                state,
                modified,
                details=parse_details(entry, info),
                auth_index=_text(entry.get("auth_index")),
                account_id=_text(info.get("chatgpt_account_id")),
            )
        )
    return entries


@dataclass(frozen=True)
class Login:
    state: str = field(repr=False)
    url: str = field(repr=False)
    guarded: bool


@dataclass(frozen=True)
class Outcome:
    auth_id: str
    adopted: bool | None


@dataclass(frozen=True)
class Routes:
    credentials: str
    start: str
    callback: str
    status: str
    cancel: str
    api_call: str


ROUTES = {
    "v8": Routes(
        "v8/management/credentials",
        "v8/management/oauth/auth-url",
        "v8/management/oauth/callback",
        "v8/management/oauth/status",
        "v8/management/oauth/session",
        "v8/management/requests/api-call",
    ),
    "v0": Routes(
        "v0/management/auth-files",
        "v0/management/codex-auth-url",
        "v0/management/oauth-callback",
        "v0/management/get-auth-status",
        "v0/management/oauth-session",
        "v0/management/api-call",
    ),
}
# The beta.7 console bridge only admits v8 inventory reads for these operations.
ROUTES[CPAMP] = replace(ROUTES["v0"], credentials=ROUTES["v8"].credentials)


class CPA:
    def __init__(self, server: str, key: str, *, transport=None):
        self.server = server_address(server)
        validate_key(key)
        self._key = key
        self.managed = self.server.endswith(CPAMP_BRIDGE)
        if self.managed:
            self.server = cpamp_address(self.server)
        self.version = CPAMP if self.managed else "v8"
        self.client = httpx.Client(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(8, connect=4),
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.client.close()
        self._key = ""

    @property
    def routes(self) -> Routes:
        return ROUTES[self.version]

    def _request(self, method: str, route: str, *, auth=True, **kwargs) -> dict:
        headers = {"Authorization": "Bearer " + self._key} if auth else {}
        url = f"{self.server}/{route}"
        try:
            response = self.client.request(method, url, headers=headers, **kwargs)
        except httpx.TimeoutException:
            raise BlockingProblem("请求超时，请检查网络和服务器状态。") from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            raise BlockingProblem("无法连接服务器，请检查地址、证书和网络。") from None
        if response.status_code in {404, 405}:
            if self.managed:
                raise Missing("请检查 CPAMP 控制前缀、版本和授权会话是否有效。")
            raise Missing("接口不存在或会话已过期，请检查 CPA 管理接口与版本。")
        if response.status_code == 401:
            if self.managed:
                raise BlockingProblem("请检查 CPAMP 管理员密钥（Admin Key），客户端密钥仅用于推理。")
            raise BlockingProblem("管理密钥无效，请重新输入。")
        if response.status_code == 403:
            raise BlockingProblem("访问被拒绝，请检查远程管理权限和 IP 限制。")
        if response.status_code == 429:
            raise BlockingProblem("请求过于频繁，请稍后再试。")
        if not response.is_success:
            raise BlockingProblem(f"管理请求未完成（HTTP {response.status_code}）。")
        try:
            data = response.json()
        except (ValueError, UnicodeError):
            raise BlockingProblem("响应不是 JSON，请检查 CPA 服务地址。") from None
        if not isinstance(data, dict):
            raise BlockingProblem("管理接口响应格式不符合预期。")
        return data

    def detect(self) -> list[Credential]:
        if self.managed:
            return self.list_credentials()
        self.version = "v8"
        try:
            return self.list_credentials()
        except Missing:
            self.version = "v0"
            return self.list_credentials()

    def list_credentials(self):
        return parse_credentials(self._request("GET", self.routes.credentials))

    def fetch_quota(self, record: Credential) -> Credential:
        # CPA resolves the placeholder on the server. Never download the auth file.
        if not all(
            re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", s) for s in (record.auth_index, record.account_id)
        ):
            raise QuotaProblem("CPA 未提供有效的账号标识，无法查询额度。")
        result = self._request(
            "POST",
            self.routes.api_call,
            json={
                "auth_index": record.auth_index,
                "method": "GET",
                "url": "https://chatgpt.com/backend-api/wham/usage",
                "header": {
                    "Authorization": "Bearer $TOKEN$",
                    "ChatGPT-Account-Id": record.account_id,
                    "Accept": "application/json",
                    "originator": "codex_cli_rs",
                },
            },
        )
        status = result.get("status_code", result.get("statusCode"))
        if status in (401, 403):
            raise QuotaProblem("额度查询被拒绝，请检查该账号的授权状态。")
        if status == 429:
            raise Problem("额度查询过于频繁，请稍后重试。")
        if status != 200:
            raise QuotaProblem("额度服务暂不可用，请稍后重试。")
        data = result.get("body")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (ValueError, RecursionError):
                data = None
        data = mapping(data)
        email = email_key(_text(data.get("email")))
        account_id = _text(data.get("account_id"))
        if (email and email != email_key(record.email)) or (
            account_id and account_id != record.account_id
        ):
            raise QuotaProblem("额度所属账号与所选记录不一致。")
        quota = parse_quota(data, int(time.time()))
        if not quota.available:
            raise QuotaProblem("未获取到可识别的额度数据。")
        return replace(
            record,
            plan=plan_name(data.get("plan_type"), record.plan),
            details=replace(record.details, quota=quota),
        )

    def start(self, email: str, target: Credential | None) -> Login:
        if self.version == "v8":
            body = {"provider": "codex", "expected_email": email, "is_webui": False}
            if target:
                body["name"] = target.name
            data = self._request("POST", self.routes.start, json=body)
        else:
            data = self._request("GET", self.routes.start)
        state = _text(data.get("state"))
        url = _text(data.get("url"))
        if not re.fullmatch(r"[\w.-]{1,256}", state, flags=re.ASCII) or data.get("status") != "ok":
            raise Problem("CPA 未返回有效授权会话。")
        try:
            check_login_url(url, state)
            if target and data.get("target_auth_id") and data["target_auth_id"] != target.id:
                raise Problem("CPA 返回的目标账号与本地选择不一致。")
        except Problem:
            self.cancel(state)
            raise
        return Login(state, url, self.version == "v8" and data.get("expected_email_enforced") is True)

    def callback(self, state: str, code: str):
        data = self._request(
            "POST",
            self.routes.callback,
            # The console verifies the Admin Key even for a loopback callback.
            auth=self.managed,
            json={"provider": "codex", "state": state, "code": code},
        )
        if data.get("status") != "ok":
            raise Problem("CPA 未接受本次授权回调。")

    def status(self, state: str) -> Outcome | None:
        data = self._request("GET", self.routes.status, params={"state": state})
        if data.get("status") == "wait":
            return None
        if data.get("status") == "ok" and data.get("saved") is not False:
            if self.managed and (data.get("saved") is not True or not _text(data.get("auth_id"))):
                raise Problem("CPAMP 未确认保存的记录标识，请先在控制台核对并同步。")
            return Outcome(_text(data.get("auth_id")), data.get("adopted"))
        if data.get("error") in {
            "codex_email_mismatch",
            "Authenticated account does not match target credential",
        }:
            raise Problem("登录账号与所选记录不一致，CPA 已拒绝保存。")
        raise Problem("CPA 授权失败或会话已过期，请重新授权。")

    def cancel(self, state: str) -> bool:
        try:
            data = self._request("DELETE", self.routes.cancel, params={"state": state}, timeout=3)
            return data.get("cancelled") is True
        except Problem:
            return False
